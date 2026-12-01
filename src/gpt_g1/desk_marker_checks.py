"""Local image gates for the reviewed wrapped-marker scene, not general VLA."""
import numpy as np
from PIL import Image
from scipy import ndimage

from .desk_marker import ROOT, read, rack_region

REFERENCE_RUN=ROOT/'data/20261105_102135_subtask_01_marker_566a93/execution'
BOXES={'precontact':(437,70,493,285),'held':(422,127,498,415),'prerelease':(422,127,498,415)}


def image(snapshot,camera):
    return np.asarray(Image.open(snapshot['images'][camera]['view_artifact']).convert('RGB'))


def template_alignment(current, reference, box, maximum_shift=8, minimum_score=.76):
    import cv2
    current=np.asarray(current);reference=np.asarray(reference)
    if current.shape!=reference.shape or current.shape!=(480,848,3):
        raise ValueError('Unexpected wrist image geometry')
    x0,y0,x1,y1=box;radius=18
    gray=cv2.cvtColor(current,cv2.COLOR_RGB2GRAY)
    previous=cv2.cvtColor(reference,cv2.COLOR_RGB2GRAY)
    template=previous[y0:y1,x0:x1]
    response=cv2.matchTemplate(gray[y0-radius:y1+radius,x0-radius:x1+radius],template,cv2.TM_CCOEFF_NORMED)
    _,score,_,location=cv2.minMaxLoc(response)
    shift=np.array(location)-radius
    if not np.isfinite(score) or score<minimum_score or max(abs(shift))>maximum_shift:
        raise ValueError(f'Wrist marker not verified: similarity={score:.3f}, displacement={shift.tolist()} px')
    return {'similarity':float(score),'shift_px':shift.tolist(),'minimum_similarity':minimum_score,'maximum_shift_px':maximum_shift}


def checkpoint_gate(phase, snapshot, planner):
    if phase not in BOXES:raise ValueError('Unknown local image checkpoint')
    reference=read(REFERENCE_RUN/f'{phase}.json')
    result=template_alignment(image(snapshot,'hand_left'),image(reference,'hand_left'),BOXES[phase])
    raw=snapshot['observation']['state']['left']['message']['end_state'][0]['position']
    if phase=='precontact':
        if not 42<=raw<=47:raise ValueError('Precontact gripper opening is incorrect')
        target=planner.grasp.copy();target[2,3]+=.08
    else:
        if not 115<=raw<119.4:raise ValueError('Marker contact opening is not verified')
        target=planner.grasp.copy() if phase=='held' else planner.release.copy()
        if phase=='held':target[2,3]+=.03
    pose=np.asarray(snapshot['poses']['left']['base_from_link'])
    if np.linalg.norm(pose[:3,3]-target[:3,3])>.003 or np.max(abs(pose[:3,:3]-target[:3,:3]))>.01:
        raise ValueError('Current tool pose does not match the reviewed image checkpoint')
    if phase=='prerelease':
        import cv2
        current=cv2.cvtColor(image(snapshot,'head'),cv2.COLOR_RGB2GRAY)
        original=cv2.cvtColor(planner.rgb,cv2.COLOR_RGB2GRAY)
        template=original[40:312,460:585]
        response=cv2.matchTemplate(current[28:324,448:597],template,cv2.TM_CCOEFF_NORMED)
        _,score,_,position=cv2.minMaxLoc(response)
        if score<.9 or max(abs(np.array(position)-12))>3:
            raise ValueError('Unoccluded right rack outline moved before release')
        result['rack_similarity']=score
    return dict(result,phase=phase,gripper_raw=raw,assessment='local_reference_image_and_measured_pose')


def final_placement_gate(initial, final):
    a=image(initial,'head').astype(float).mean(axis=2)
    b=image(final,'head').astype(float).mean(axis=2)
    if a.shape!=(600,960) or b.shape!=a.shape:raise ValueError('Unexpected head image geometry')
    mask=(a[:130,275:390]-b[:130,275:390])>35
    mask=ndimage.binary_closing(mask,iterations=2)
    y,x=np.nonzero(mask)
    if not 500<=len(x)<=2300:raise ValueError('Placed marker silhouette is not verified in the left cup')
    xy=np.c_[x+275,y]
    values,vectors=np.linalg.eigh(np.cov(xy.T))
    axis=vectors[:,1];length=np.ptp((xy-xy.mean(axis=0))@axis)
    if values[0]<=0 or values[1]/values[0]<8 or not 65<=length<=145:
        raise ValueError('Left-cup change does not have the marker silhouette')
    # The original tabletop marker must also have left its starting footprint.
    region=initial.get('marker_bbox')
    if region is None:
        from .desk_marker import marker_region
        region=marker_region(image(initial,'head'))['bbox']
    x0,y0,x1,y1=region
    fraction=float(np.mean(b[y0:y1,x0:x1]-a[y0:y1,x0:x1]>35))
    if fraction<.35:raise ValueError('Marker still appears at its original tabletop position')
    return {'left_cup_changed_pixels':len(x),'elongation':float(values[1]/values[0]),
            'length_px':float(length),'tabletop_cleared_fraction':fraction,
            'assessment':'local_before_after_image_check'}


def release_geometry_gate(snapshot, planner):
    """Pose plus independently visible rack outline; held shape checked earlier."""
    import cv2
    actual=np.asarray(snapshot['poses']['left']['base_from_link'])
    if (np.linalg.norm(actual[:3,3]-planner.release[:3,3])>.003 or
            np.max(abs(actual[:3,:3]-planner.release[:3,:3]))>.01):
        raise ValueError('Release pose differs from the checked current target')
    current=cv2.cvtColor(image(snapshot,'head'),cv2.COLOR_RGB2GRAY)
    original=cv2.cvtColor(planner.rgb,cv2.COLOR_RGB2GRAY)
    response=cv2.matchTemplate(current[28:324,448:597],original[40:312,460:585],cv2.TM_CCOEFF_NORMED)
    _,score,_,position=cv2.minMaxLoc(response)
    if score<.9 or max(abs(np.array(position)-12))>3:
        raise ValueError('Unoccluded rack moved before marker release')
    return dict(assessment='checked_current_release_pose_and_live_rack_outline',
                rack_similarity=float(score),rack_shift_px=(np.array(position)-12).tolist(),
                target_definition='user_photo_02_step_01_pen')
