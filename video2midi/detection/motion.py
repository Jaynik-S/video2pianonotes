"""Source-registered validation of spatial measurements in cluttered scrolling fields."""
from collections import deque
from dataclasses import dataclass, replace

import cv2
import numpy as np

from .observations import BarObservation


@dataclass
class _Sample:
    time: float
    position: float
    pixels: np.ndarray
    edges: np.ndarray
    candidates: tuple


class MotionEvidence:
    """A bounded history of original source samples; historical pixels never become new frames."""

    max_age = .75
    max_samples = 7
    max_bytes = 32 * 1024**2

    def __init__(self, region):
        self.region = region
        self.spacing = float(np.median(region.local_spacings))
        self.samples = deque()
        self._anchor = None
        self._last_position = None

    def reset(self):
        self.samples.clear()
        self._anchor = self._last_position = None

    def _shift(self, features):
        height, width = features.shape
        spacing = self.spacing * width / (self.region.right-self.region.left)
        group = max(5, round(spacing))
        proposals = []
        # Top and bottom portions are independent evidence. The strike end
        # may be dominated by sparks while upper cap textures keep scrolling.
        for first,last in ((0,height//2),(height//2,height)):
            pad=max(3,height//3)
            search=cv2.copyMakeBorder(features,pad,pad,0,0,cv2.BORDER_CONSTANT)
            votes=[]
            for x in range(0,width,group):
                tile=self._anchor[first:last,x:x+group]
                if np.max(np.abs(tile)) < 8:
                    continue
                scores=cv2.matchTemplate(search[first:first+len(tile)+2*pad,x:x+group],tile,cv2.TM_CCORR_NORMED).ravel()
                best=int(scores.argmax())
                strength=float(scores[best])
                scores[max(0,best-2):best+3]=0
                if strength<.35 or strength-float(scores.max())<max(.065,.5-strength):
                    continue
                weights=np.abs(tile).sum(axis=0)
                center=x+np.average(np.arange(weights.size),weights=weights)
                votes.append((best-pad,center))
            if len(votes)<2:
                continue
            clusters=[(sum(abs(other-delta)<=1 for other,_ in votes),delta) for delta,_ in votes]
            count,best=max(clusters)
            near=[(delta,x) for delta,x in votes if abs(delta-best)<=1]
            if (best<=0 or count<2 or max(x for _,x in near)-min(x for _,x in near)<spacing
                    or any(n>=count and abs(delta-best)>2 for n,delta in clusters)):
                continue
            proposals.append((count,float(np.median([d for d,_ in near]))))
        if not proposals or (len(proposals)==2 and proposals[0][0]==proposals[1][0]
                             and abs(proposals[0][1]-proposals[1][1])>2):
            return None
        return max(proposals)[1]*(self.region.bottom-self.region.top)/(height+2)

    def _cap(self, old, current, item, lower, shift):
        r=self.region
        edge=item.y + (item.height if lower else 0) - r.top
        expected=edge+round(shift)
        radius=max(2,round(self.spacing*.16))
        tolerance=max(2,round(self.spacing*.18))
        if edge-radius<0 or edge+radius>len(old) or expected-radius<0 or expected+radius>len(current):
            return None
        x=item.x-r.left
        patch=old[edge-radius:edge+radius,x:x+item.width]
        # This source strip must contain a physical cap transition across
        # columns. An isolated spark or uniform piece of a long side is insufficient.
        if np.mean(np.ptp(patch,axis=0)>=5)<.35:
            return None
        start=max(0,expected-radius-tolerance)
        strip=current[start:min(len(current),expected+radius+tolerance),x:x+item.width]
        # Score the signed vertical transition. An unchanged vertical rail
        # has a similar color profile at every row and cannot localize a cap.
        edges=lambda a: a[2:].astype(np.float32)-a[:-2]
        scores=cv2.matchTemplate(edges(strip),edges(patch),cv2.TM_CCORR_NORMED).ravel()
        best=int(scores.argmax())
        if scores[best]<.52:
            return None
        actual=start+best+radius
        measured=current[actual-radius:actual+radius,x:x+item.width]
        if np.mean(np.ptp(measured,axis=0)>=5)<.35:
            return None
        return actual+r.top, float(scores[best])

    def _measured(self, old, gray, item, shift, raw, cap):
        r=self.region
        projected_top=item.y+shift
        projected_bottom=item.y+item.height+shift
        if projected_bottom<=r.top+2 or projected_top>=r.bottom-2:
            return None
        top_clipped=projected_top<=r.top and item.top_clipped
        bottom_clipped=projected_bottom>=r.bottom
        if item.top_clipped and not top_clipped or item.bottom_clipped and not bottom_clipped:
            return None
        top=None if top_clipped else cap(old,gray,item,False,shift)
        bottom=None if bottom_clipped else cap(old,gray,item,True,shift)
        if top is None and bottom is None:
            return None
        y=top[0] if top else max(r.top,round(projected_top))
        end=bottom[0] if bottom else min(r.bottom,round(projected_bottom))
        if end-y<3:
            return None
        x=item.x-r.left
        side_radius=max(2,round(self.spacing*.16))
        sides=[]
        for col in (x,x+item.width):
            left=max(0,col-side_radius)
            right=min(gray.shape[1],col+side_radius+1)
            strip=gray[y-r.top:end-r.top,left:right]
            if strip.shape[1]<3:
                continue
            gradients=strip[:,2:].astype(np.int16)-strip[:,:-2]
            strength=np.max(np.abs(np.median(gradients,axis=0)))
            sides.append(strength>=5)
        if not any(sides):
            return None
        if bottom_clipped:
            # Only actual paired source structure at the border supplies its
            # one-sided constraint. Projection alone leaves the edge unknown.
            bottom_clipped=any(c.key_index==item.key_index and c.bottom_clipped
                               and min(item.x+item.width,c.x+c.width)-max(item.x,c.x)>=item.width*.5
                               for c in raw)
        partial=replace(item,y=y,height=end-y,top_clipped=top_clipped,bottom_clipped=bool(bottom_clipped),
                        top_occluded=top is None and not top_clipped,bottom_occluded=bottom is None and not bottom_clipped)
        return partial, min(v[1] for v in (top,bottom) if v)

    def _near(self,a,b):
        band=max(3, self.spacing*.22)
        return (a.key_index==b.key_index and abs(a.x+a.width/2-b.x-b.width/2)<band
                and abs(a.y-b.y)<=band and abs(a.y+a.height-b.y-b.height)<=band)

    def _same_body(self,item,other):
        if self._near(item,other):
            return True
        return (item.key_index==other.key_index
                and min(item.x+item.width,other.x+other.width)-max(item.x,other.x)>=min(item.width,other.width)*.5
                and min(abs(item.y-other.y),abs(item.y+item.height-other.y-other.height))<=self.spacing*.24
                and min(item.y+item.height,other.y+other.height)-max(item.y,other.y)>min(item.height,other.height)*.55)

    def _clutter(self, gray, edges, evidence):
        # Edges moving with the field and stationary screen overlays are
        # already visible to the spatial observer. Look only for current
        # structure unexplained by either in independent source pictures.
        if len(evidence) < 2:
            return set()
        old = (evidence[0],evidence[len(evidence)//2])
        first = max(round(shift) for _,shift in old)
        if first >= len(gray):
            return set()
        novel = edges[first:].copy()
        for sample,shift in old:
            dy = round(shift)
            support = cv2.bitwise_or(sample.edges[first:], sample.edges[first-dy:len(gray)-dy])
            novel[support!=0] = 0
        counts = np.count_nonzero(novel,axis=0)
        total = np.r_[0,np.cumsum(counts)]
        radius = round(self.spacing*1.5)
        active = set()
        for key,x in zip(self.region.key_indices,self.region.pin_x):
            center = round(x-self.region.left)
            count = total[min(len(counts),center+radius)]-total[max(0,center-radius)]
            if count >= max(7,self.spacing*.60):
                active.add(key)
        return active

    def _supported_partial(self, gray, previous, top, bottom, evidence, cap):
        r=self.region
        x,w=previous.x,previous.width
        answers=[]
        for lower,expected in ((False,top),(True,bottom)):
            if not r.top+3<expected<r.bottom-3:
                continue
            votes=[]
            for sample,shift in evidence:
                local=[]
                for old in sample.candidates:
                    if (old.key_index!=previous.key_index or min(w,old.width)<.55*max(w,old.width)
                            or abs(x+w/2-old.x-old.width/2)>self.spacing*.26
                            or (old.bottom_clipped if lower else old.top_clipped)):
                        continue
                    y=old.y+(old.height if lower else 0)
                    if abs(y+shift-expected)>self.spacing*.45:
                        continue
                    measured=cap(sample.pixels,gray,old,lower,shift)
                    if measured is not None and abs(measured[0]-expected)<=self.spacing*.4:
                        local.append(measured)
                if local:
                    votes.append(max(local,key=lambda pair:pair[1]))
            for y,strength in votes:
                matches=[quality for at,quality in votes if abs(y-at)<=max(2,self.spacing*.1)]
                if len(matches)>=2:
                    answers.append((len(matches),sum(matches)/len(matches),strength,lower,y))
        if not answers:
            return None
        _,_,strength,lower,y=max(answers)
        first=round(top) if lower else y
        last=y if lower else round(bottom)
        first,last=max(r.top,first),min(r.bottom,last)
        if last-first<4:
            return None
        band=max(3,round(self.spacing*.20))
        for side in (x,x+w):
            center=side-r.left
            strip=gray[first-r.top:last-r.top,max(0,center-band):center+band+1]
            if strip.shape[1]<3 or np.max(np.abs(np.median(strip[:,2:].astype(np.int16)-strip[:,:-2],axis=0)))<5:
                return None
        return replace(previous,y=first,height=last-first,top_clipped=False,bottom_clipped=False,
                       top_occluded=lower,bottom_occluded=not lower,confidence=strength)

    def _connected_cap_rail(self, gray, child, body, lower):
        """Positive original-pixel continuation, without closing edge gaps."""
        r=self.region
        cap=body.y+(body.height if lower else 0)
        if lower:
            start=max(r.top+1,body.y)
            end=min(cap-1,cap-1 if child.top_clipped else child.y)
        else:
            start=max(cap+1,cap+1 if child.bottom_clipped else child.y+child.height)
            end=min(r.bottom-1,body.y+body.height)
        if end-start<3:
            return False
        radius=max(2,round(self.spacing*.16))
        left=max(r.left,body.x-radius-2)
        right=min(r.right,body.x+body.width+radius+3)
        top=max(r.top,min(start,child.y)-2)
        bottom=min(r.bottom,max(end,child.y+child.height)+2)
        patch=gray[top-r.top:bottom-r.top,left-r.left:right-r.left]
        # Components and gradients are local transient work, not new history.
        if patch.size*12>self.max_bytes:
            return False
        rails=[]
        for side in (body.x,body.x+body.width):
            a,b=max(left,side-radius),min(right,side+radius+1)
            strip=gray[int(start)-r.top:int(end)-r.top,a-r.left:b-r.left]
            if strip.shape[1]<3:
                return False
            gradient=strip[:,2:].astype(np.int16)-strip[:,:-2]
            if np.max(np.abs(np.median(gradient,axis=0)))<5:
                return False
            rails.append((a,b))
        # Foreground material can be connected even when its inner/outer
        # Canny curves are separate. Every positive pixel is original contrast;
        # no closing, dilation, registration or ROI padding supplies a bridge.
        background=np.median(np.c_[patch[:,:2],patch[:,-2:]],axis=1).astype(np.int16)
        contrast=patch.astype(np.int16)-background[:,None]
        child_pixels=contrast[max(top,child.y)-top:min(bottom,child.y+child.height)-top,
                              child.x-left:child.x+child.width-left]
        polarity=1 if np.maximum(child_pixels,0).sum()>=np.maximum(-child_pixels,0).sum() else -1
        _,labels=cv2.connectedComponents((contrast*polarity>=5).astype(np.uint8))
        def components(part):
            return set(int(v) for v in np.unique(part) if v)
        first=max(top+1,child.y)
        last=min(bottom-1,child.y+child.height)
        ids=components(labels[int(first)-top:int(last)-top,
                              max(left+1,child.x)-left:min(right-1,child.x+child.width)-left])
        if not ids:
            return False
        return any(ids & components(labels[int(start)-top:int(end)-top,a-left:b-left])
                   for a,b in rails)

    def _rim_of_body(self, gray, child, body, evidence):
        if (child is body or child.key_index!=body.key_index
                or child.top_occluded or child.bottom_occluded
                or not body.x<=child.x or child.x+child.width>body.x+body.width):
            return False
        for lower,measured in ((False,body.top_measured),(True,body.bottom_measured)):
            if not measured:
                continue
            cap=body.y+(body.height if lower else 0)
            # Half-open pixel containment: a preceding/following independent
            # body touching this cap at its opposite end is NOT a rim view.
            contained=(child.y<cap<=child.y+child.height if lower
                       else child.y<=cap<child.y+child.height)
            if not contained or not self._connected_cap_rail(gray,child,body,lower):
                continue
            support=set()
            for sample,shift in evidence:
                for old in sample.candidates:
                    if (old.key_index!=body.key_index or not (old.top_measured and old.bottom_measured)
                            or min(old.width,body.width)<.7*max(old.width,body.width)
                            or abs(old.x+old.width/2-body.x-body.width/2)>self.spacing*.22
                            or child.x<old.x or child.x+child.width>old.x+old.width):
                        continue
                    old_cap=old.y+(old.height if lower else 0)
                    if abs(old_cap+shift-cap)>max(3,self.spacing*.22):
                        continue
                    opposite=old.y+(0 if lower else old.height)+shift
                    if (opposite>=child.y if lower else opposite<=child.y+child.height):
                        continue
                    # The opposite bound must be an exposed cap in THIS
                    # original picture, not a projected/inferred bar length.
                    actual=self._cap(sample.pixels,sample.pixels,old,not lower,0.)
                    if actual is None or abs(actual[0]-(old.y if lower else old.y+old.height))>1:
                        continue
                    previous=replace(child,y=round(child.y-shift))
                    if self._connected_cap_rail(sample.pixels,previous,old,lower):
                        support.add(sample.time)
                        break
                if len(support)>=2:
                    return True
        return False

    def _open_body_lanes(self, result, evidence):
        """ROI-open ancestry enables a search, never supplies a measurement."""
        active=set()
        for current in result.candidates:
            projections=[]
            for sample,shift in evidence:
                for old in sample.candidates:
                    if (old.key_index!=current.key_index or not (old.top_measured and old.bottom_measured)
                            or current.x<old.x or current.x+current.width>old.x+old.width):
                        continue
                    top,bottom=old.y+shift,old.y+old.height+shift
                    if (bottom<self.region.bottom
                            or not current.y-1<=top<current.y+current.height):
                        continue
                    projections.append((replace(old,y=top),sample.time))
            for body,_ in projections:
                times={time for other,time in projections if self._near(body,other)
                       and min(body.width,other.width)>=.7*max(body.width,other.width)}
                if len(times)>=2:
                    active.add(current.key_index)
                    break
        return active

    def _resolve(self, roi, gray, edges, position, result):
        # Use well-separated past measurements only, never a previous filtered
        # observation. Each support vote has a distinct original timestamp.
        evidence=[(sample,position-sample.position) for sample in self.samples
                  if position-sample.position >= self.spacing*.45]
        active = self._clutter(gray, edges, evidence) | self._open_body_lanes(result,evidence)
        if not active:
            return result
        # Several raw envelopes can query the same original cap at this PTS.
        # Reuse only that identical pixel correlation within this call.
        cap_matches={}
        def cap(old,current,item,lower,shift):
            key=(id(old),id(current),id(item),lower,shift)
            if key not in cap_matches:
                cap_matches[key]=self._cap(old,current,item,lower,shift)
            return cap_matches[key]
        # Require agreement before registration searches: two unrelated
        # historical fragments must not converge accidentally on a present cap.
        seeds=[]
        for sample,shift in evidence:
            for item in sample.candidates:
                if item.key_index not in active:
                    continue
                y=max(self.region.top,round(item.y+shift))
                bottom=min(self.region.bottom,round(item.y+item.height+shift))
                if bottom-y>=3:
                    seed=replace(item,y=y,height=bottom-y)
                    seeds.append((seed,sample,item,shift))
        proposals=[]
        for seed,sample,item,shift in seeds:
            supporters={other.time for candidate,other,_,_ in seeds if self._near(seed,candidate)
                        and min(seed.width,candidate.width)>=.7*max(seed.width,candidate.width)}
            if len(supporters)<2:
                continue
            measured=self._measured(sample.pixels,gray,item,shift,result.candidates,cap)
            if measured:
                candidate,strength=measured
                proposals.append((candidate,strength,sample.time,len(supporters)))
        established=[]
        # Resolve physical rim ancestry before envelope NMS can discard the
        # partly visible body in favor of its closed contrast-level cap.
        proposals=[entry for entry in proposals
                   if not any(self._rim_of_body(gray,entry[0],other[0],evidence)
                              for other in proposals)]
        for candidate,strength,t,count in sorted(proposals,key=lambda e:(-e[3],e[0].top_occluded or e[0].bottom_occluded,-e[1])):
            if any(self._same_body(candidate,other) for other in established):
                continue
            if any(other_t!=t and self._near(candidate,other) for other,_,other_t,_ in proposals):
                established.append(candidate)
        selected=[]
        for item in result.candidates:
            if item.key_index not in active:
                selected.append(item)
                continue
            # Preserve the original measurement whenever the reconstructed
            # source caps agree; only a missing or corrupted geometry needs repair.
            if any(not (other.top_occluded or other.bottom_occluded) and self._near(item,other)
                   and max(abs(item.y-other.y),abs(item.y+item.height-other.y-other.height))<=2
                   and abs(item.width-other.width)<=2 for other in established):
                selected.append(item)
                continue
            if any(not (other.top_occluded or other.bottom_occluded)
                   and self._same_body(item,other) for other in established):
                continue
            checked=agreed=0
            for sample,shift in evidence:
                edges=[leading for leading,clipped in ((False,item.top_clipped),(True,item.bottom_clipped))
                       if not clipped and self.region.top+3 < item.y+(item.height if leading else 0)-shift < self.region.bottom-3]
                if not edges:
                    continue
                checked+=1
                compatible = any(
                    old.key_index == item.key_index
                    and min(old.width,item.width) >= .73*max(old.width,item.width)
                    and abs(old.x+old.width/2-item.x-item.width/2)<=self.spacing*.22
                    and any(abs(old.y+(old.height if lower else 0)+shift-item.y-(item.height if lower else 0))
                            <= max(2,self.spacing*.10) for lower in edges)
                    for old in sample.candidates)
                if compatible and all(cap(gray,sample.pixels,item,edge,-shift) for edge in edges):
                    agreed+=1
            if checked<2 or agreed>=max(2,checked*.5):
                selected.append(item)
        # A missing cap can corrupt complete spatial envelopes in different
        # ways. Search each independently projected cap once, keeping the other
        # bound explicitly unknown. These proposals can only update existing
        # tracker identities after ordinary current measurements have matched.
        searched=[]
        for seed,sample,item,shift in seeds:
            top,bottom=item.y+shift,item.y+item.height+shift
            if any(other.key_index==item.key_index
                   and min(other.width,item.width)>=.7*max(other.width,item.width)
                   and abs(other.x+other.width/2-item.x-item.width/2)<self.spacing*.22
                   and abs(other.y-top)<max(2,self.spacing*.1)
                   and abs(other.y+other.height-bottom)<max(2,self.spacing*.1)
                   for other in searched):
                continue
            searched.append(replace(item,y=top,height=bottom-top))
            partial=self._supported_partial(gray,item,top,bottom,evidence,cap)
            if partial is None:
                continue
            if any(other.key_index==partial.key_index
                   and min(other.width,partial.width)>=.55*max(other.width,partial.width)
                   and abs(other.x+other.width/2-partial.x-partial.width/2)<self.spacing*.26
                   and ((partial.top_measured and other.top_measured
                         and abs(partial.y-other.y)<=max(2,self.spacing*.1))
                        or (partial.bottom_measured and other.bottom_measured
                            and abs(partial.y+partial.height-other.y-other.height)<=max(2,self.spacing*.1)))
                   for other in (*selected,*established)):
                continue
            established.append(partial)
        for item in established:
            if not any(self._near(item,other) for other in selected):
                # Sample current visible material, including both rail strips
                # of an open rim. Do not assign a historical color to this PTS.
                y,x=item.y-self.region.top,item.x-self.region.left
                patch=roi[y:y+item.height,x:x+item.width]
                rim=max(1,min(3,item.width//4))
                flanks=np.concatenate((patch[:,:rim].reshape(-1,3),patch[:,-rim:].reshape(-1,3)))
                rgb=tuple(int(v) for v in np.median(flanks,axis=0)[::-1])
                selected.append(replace(item,rgb=rgb))
        selected=[item for item in selected
                  if not any(self._rim_of_body(gray,item,body,evidence) for body in selected)]
        return replace(result,candidates=tuple(sorted(selected,key=lambda i:(i.key_index,i.y,i.x))))

    def observe(self, frame, result):
        r=self.region
        roi=frame[r.top:r.bottom,r.left:r.right]
        time=result.timestamp
        if min(roi.shape[:2])<16 or roi.size>self.max_bytes:
            return result
        gray=roi.max(axis=2)
        small=cv2.resize(gray,(min(320,gray.shape[1]),min(384,gray.shape[0])),interpolation=cv2.INTER_AREA)
        features=small[2:].astype(np.float32)-small[:-2]
        while self.samples and time-self.samples[0].time>self.max_age:
            self.samples.popleft()
        if not self.samples:
            self.reset()
        shift=self._shift(features) if self.samples else None
        position=self.samples[-1].position+shift if shift is not None else None
        advancing=position is not None and (self._last_position is None or position>self._last_position+.15)
        self._last_position=position
        edges=cv2.Canny(gray,25,50)
        measured=self._resolve(roi,gray,edges,position,result) if advancing else result
        if not self.samples or time-self.samples[-1].time>=self.max_age/self.max_samples:
            if shift is None:
                self.reset()
                position=0.
            limit=min(self.max_samples,(self.max_bytes-features.nbytes)//(gray.nbytes+edges.nbytes))
            if limit<2:
                return result
            while len(self.samples)>=limit:
                self.samples.popleft()
            self.samples.append(_Sample(time,position,gray,cv2.dilate(edges,None),result.candidates))
            self._anchor=features
        return measured
