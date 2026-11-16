"""Capture and conversion workers with GUI-thread controllers and bounded work."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import copy
import threading

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal, Slot

from video2midi.detection.regions import DetectionRegion
from video2midi.detection.observations import ObservationResult, SpatialBarDetector


@dataclass(frozen=True)
class AdaptivePreview:
    """Source-pixel spatial diagnostics, never sounding notes or tracker state."""
    region: DetectionRegion
    observations: ObservationResult


class _PreviewWorker(QObject):
    completed = Signal(object)

    def __init__(self):
        super().__init__()
        self.capture = None
        self.info = None
        self.index = None
        self.next_index = 0
        self.cache = OrderedDict()
        self.cache_bytes = 0

    def _release(self):
        if self.capture is not None:
            self.capture.release()
        self.capture = None
        self.info = None
        self.index = None
        self.cache.clear()
        self.cache_bytes = 0

    def _read(self, index):
        import cv2
        if index in self.cache:
            self.cache.move_to_end(index)
            self.index = index
            return self.cache[index].copy()
        if index != self.next_index:
            if not self.capture.set(cv2.CAP_PROP_POS_FRAMES, index):
                raise ValueError(f'Cannot seek to frame {index}')
        success, image = self.capture.read()
        if not success or image is None:
            raise ValueError(f'Cannot read video frame {index}')
        image = image.copy()
        self.next_index = index + 1
        self.index = index
        self._remember(index, image)
        return image.copy()

    def _remember(self, index, image):
        previous = self.cache.pop(index, None)
        if previous is not None:
            self.cache_bytes -= previous.nbytes
        if image.nbytes <= 64 * 1024 * 1024:
            self.cache[index] = image
            self.cache_bytes += image.nbytes
            while len(self.cache) > 8 or self.cache_bytes > 64 * 1024 * 1024:
                _, removed = self.cache.popitem(last=False)
                self.cache_bytes -= removed.nbytes

    def _open(self, path, index):
        import cv2
        from video2midi.engine import inspect_video
        info = inspect_video(path)
        capture = cv2.VideoCapture(str(path))
        try:
            if not capture.isOpened():
                raise ValueError(f'Cannot open video: {path}')
            index = max(0, min(index, info.frame_count - 1))
            if index and not capture.set(cv2.CAP_PROP_POS_FRAMES, index):
                raise ValueError(f'Cannot seek to frame {index}')
            success, image = capture.read()
            if not success or image is None:
                raise ValueError(f'Cannot read video frame {index}')
        except Exception:
            capture.release()
            raise
        self._release()
        self.capture, self.info = capture, info
        self.index, self.next_index = index, index + 1
        image = image.copy()
        self._remember(index, image)
        return info, index, image.copy()

    @Slot(object)
    def execute(self, command):
        response = dict(command)
        try:
            if command['kind'] == 'shutdown':
                self._release()
                QThread.currentThread().quit()
                return
            if command['kind'] == 'open':
                info, index, image = self._open(command['path'], command['index'])
                response.update(info=info, index=index, image=image)
            elif command['kind'] == 'seek':
                index = max(0, min(command['index'], self.info.frame_count - 1))
                response['index'], response['image'] = index, self._read(index)
            elif command['kind'] == 'classify':
                from video2midi.engine import classify_frame
                calibration = command['calibration']
                image = self._read(command['index'])
                if calibration.settings.detection_mode == 'adaptive':
                    region = DetectionRegion.from_calibration(calibration)
                    observations = SpatialBarDetector(region, calibration.settings.adaptive_sensitivity).observe(image)
                    response['adaptive'] = AdaptivePreview(region, observations)
                else:
                    response['detections'] = classify_frame(image, calibration.settings, calibration, preview=True)
        except Exception as exc:
            response['error'] = str(exc)
        self.completed.emit(response)


class PreviewController(QObject):
    loaded = Signal(object)
    frameReady = Signal(int, object)
    detectionReady = Signal(object)
    adaptiveReady = Signal(object)
    diagnosticsCleared = Signal()
    diagnosticError = Signal(str)
    error = Signal(str)
    idle = Signal()
    _command = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = QThread(self)
        # Active decoding needs performance service on Windows hybrid CPUs.
        self._thread.setServiceLevel(QThread.QualityOfService.High)
        self._worker = _PreviewWorker()
        self._worker.moveToThread(self._thread)
        self._command.connect(self._worker.execute)
        self._worker.completed.connect(self._completed)
        self._thread.finished.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._stopped)
        self._generation = 0
        self._opened_generation = None
        self._frame_revision = 0
        self._detection_revision = 0
        self._delivered_index = None
        self._target = 0
        self._path = None
        self._active_path = None
        self._active_index = 0
        self._calibration = None
        self._inflight = False
        self._closing = False
        self._failed = False
        self._restoring = False
        self._thread.start()

    @property
    def is_running(self):
        return self._thread is not None

    def open(self, path):
        if self._closing:
            return
        self._generation += 1
        self._frame_revision += 1
        self.invalidate_diagnostics()
        self._path, self._target = str(path), 0
        self._calibration = None
        self._delivered_index = None
        self._failed = False
        self._restoring = False
        self._dispatch()

    def seek(self, index):
        if self._closing or self._path is None:
            return
        self._target = max(0, int(index))
        self._frame_revision += 1
        self.invalidate_diagnostics()
        self._dispatch()

    def invalidate_diagnostics(self):
        """Reject in-flight classifications immediately, including before debounce."""
        self._detection_revision += 1
        self._calibration = None
        self.diagnosticsCleared.emit()

    def classify(self, calibration):
        if self._closing or self._path is None:
            return
        self.invalidate_diagnostics()
        self._calibration = copy.deepcopy(calibration)
        self._dispatch()

    def _dispatch(self):
        if self._inflight or self._thread is None:
            return
        if self._closing:
            self._inflight = True
            self._command.emit({'kind': 'shutdown'})
            return
        if self._path is None or self._failed:
            return
        command = {'generation': self._generation, 'frame_revision': self._frame_revision,
                   'detection_revision': self._detection_revision, 'index': self._target}
        if self._opened_generation != self._generation:
            command.update(kind='open', path=self._path, restore=self._restoring)
        elif self._delivered_index != self._target:
            command['kind'] = 'seek'
        elif self._calibration is not None:
            command.update(kind='classify', calibration=self._calibration)
            self._calibration = None
        else:
            self.idle.emit()
            return
        self._inflight = True
        self._command.emit(command)

    @Slot(object)
    def _completed(self, response):
        self._inflight = False
        if self._closing:
            self._dispatch()
            return
        if response['generation'] != self._generation:
            self._dispatch()
            return
        if (response['kind'] == 'classify' and response['detection_revision'] != self._detection_revision
                or response['kind'] == 'seek' and response['frame_revision'] != self._frame_revision):
            self._dispatch()
            return
        if 'error' in response:
            self._failed = response['kind'] == 'open'
            if response['kind'] == 'open' and self._active_path is not None and not response.get('restore'):
                # An ignored successful open may have replaced the worker's capture.
                # Reopen the last committed source before exposing any more frames.
                self._path = self._active_path
                self._target = self._active_index
                self._delivered_index = self._opened_generation = None
                self._failed = False
                self._restoring = True
            elif response.get('restore'):
                self._restoring = False
            if response['kind'] == 'seek':
                self._delivered_index = self._target
            self.diagnosticsCleared.emit()
            if (response['kind'] == 'classify'
                    and response['calibration'].settings.detection_mode == 'adaptive'):
                self.diagnosticError.emit(response['error'])
            else:
                self.error.emit(response['error'])
            self._dispatch()
            return
        if response['kind'] == 'open':
            self._opened_generation = self._generation
            self._active_path = response['path']
            self._restoring = False
            self._target = min(self._target, response['info'].frame_count - 1)
            if not response.get('restore'):
                self.loaded.emit(response['info'])
            if response['generation'] != self._generation:
                self._dispatch()
                return
        if 'image' in response and response['frame_revision'] == self._frame_revision:
            self._target = response['index']
            self._delivered_index = response['index']
            self._active_index = response['index']
            self.frameReady.emit(response['index'], response['image'])
        if 'detections' in response and response['detection_revision'] == self._detection_revision:
            self.detectionReady.emit(response['detections'])
        if 'adaptive' in response and response['detection_revision'] == self._detection_revision:
            self.adaptiveReady.emit(response['adaptive'])
        self._dispatch()

    def shutdown(self):
        self._closing = True
        self._calibration = None
        self._dispatch()

    @Slot()
    def _stopped(self):
        # finished() precedes native thread-local cleanup; wait(0) never blocks the GUI.
        if not self._thread.wait(0):
            QTimer.singleShot(1, self._stopped)
            return
        thread, self._thread = self._thread, None
        self._worker = None
        self._inflight = False
        thread.deleteLater()
        self.idle.emit()


class _ConversionWorker(QObject):
    progress = Signal(int, int)
    finished = Signal(object)
    error = Signal(str)
    done = Signal()

    def __init__(self, request, partial, cancel):
        super().__init__()
        self.request = request
        self.partial, self.cancel = partial, cancel

    @Slot()
    def run(self):
        try:
            from video2midi.engine import convert_video
            result = convert_video(self.request, self.progress.emit, self.stop_requested)
            self.finished.emit(result)
        except Exception as exc:
            self.error.emit(str(exc))
        finally:
            self.done.emit()

    def stop_requested(self):
        return 'cancel' if self.cancel.is_set() else ('partial' if self.partial.is_set() else None)


class ConversionController(QObject):
    progress = Signal(int, int)
    finished = Signal(object)
    error = Signal(str)
    idle = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = self._worker = None
        self._partial = threading.Event()
        self._cancel = threading.Event()

    @property
    def is_running(self):
        return self._thread is not None

    def start(self, request):
        if self._thread is not None:
            raise RuntimeError('A conversion is already running')
        self._partial.clear()
        self._cancel.clear()
        self._thread = QThread(self)
        self._thread.setServiceLevel(QThread.QualityOfService.High)
        self._worker = _ConversionWorker(copy.deepcopy(request), self._partial, self._cancel)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self.progress)
        self._worker.finished.connect(self.finished)
        self._worker.error.connect(self.error)
        self._worker.done.connect(self._thread.quit, Qt.DirectConnection)
        self._thread.finished.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._stopped)
        self._thread.start()

    def stop(self, mode='cancel'):
        if mode not in ('partial', 'cancel'):
            raise ValueError('Stop mode must be partial or cancel')
        (self._cancel if mode == 'cancel' else self._partial).set()

    def shutdown(self):
        self.stop('cancel')
        if self._thread is None:
            self.idle.emit()

    @Slot()
    def _stopped(self):
        if not self._thread.wait(0):
            QTimer.singleShot(1, self._stopped)
            return
        thread, self._thread = self._thread, None
        self._worker = None
        thread.deleteLater()
        self.idle.emit()
