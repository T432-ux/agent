#!/usr/bin/env python3
"""Check fixed factory stereo calibration against recorded H.264 images, offline.

No parameters are fitted. Four possible EEPROM eye/direction assignments are
compared using feature correspondences, epipolar residual and positive depth.
The selected packet timestamps bound software timestamp skew, not exposure sync.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]


def decoded_packets(capture,view):
    stream=capture/view['stream_file']
    if hashlib.sha256(stream.read_bytes()).hexdigest()!=view['sha256']:
        raise ValueError('Capture stream hash mismatch')
    probe=subprocess.run(['ffprobe','-v','error','-f','h264','-show_frames','-select_streams','v:0',
                          '-show_entries','frame=pkt_pos','-of','json',str(stream)],
                         capture_output=True,text=True,timeout=30,check=True)
    units={p['offset']:p for p in view['access_units']}
    frames=json.loads(probe.stdout)['frames']
    result=[]
    for i,f in enumerate(frames):
        packet=units.get(int(f['pkt_pos']))
        if packet is None:
            raise ValueError('Decoded frame does not map to a recorded access unit')
        result.append({'frame_index':i,**packet})
    return result


def extract(capture,view,frame,output):
    subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','h264','-i',
                    str(capture/view['stream_file']),'-vf',f"select=eq(n\\,{frame['frame_index']})",
                    '-frames:v','1',str(output)],capture_output=True,check=True,timeout=30)
    image=cv2.imread(str(output))
    if image is None:
        raise ValueError('Cannot decode selected frame')
    return image


def scaled(intrinsic,size):
    K=np.asarray(intrinsic['K'],float).copy()
    K[0,:]*=size[0]/intrinsic['width']
    K[1,:]*=size[1]/intrinsic['height']
    return K,np.asarray(intrinsic['D'],float)


def evaluate(left,right,calibration,size):
    sift=cv2.SIFT_create(nfeatures=4000)
    kp1,d1=sift.detectAndCompute(left,None)
    kp2,d2=sift.detectAndCompute(right,None)
    if d1 is None or d2 is None:
        raise ValueError('No stereo image features')
    matches=[m for m,n in cv2.BFMatcher().knnMatch(d1,d2,k=2) if m.distance<.7*n.distance]
    if len(matches)<80:
        raise ValueError('Insufficient stereo correspondences')
    p1=np.float64([kp1[m.queryIdx].pt for m in matches]).reshape(-1,1,2)
    p2=np.float64([kp2[m.trainIdx].pt for m in matches]).reshape(-1,1,2)
    R=np.asarray(calibration['stereo']['rotation_matrix_rows'])
    T=np.asarray(calibration['stereo']['translation_m'])
    candidates=[]
    matrices={}
    for swap in [False,True]:
        for inverse in [False,True]:
            a,b=('right','left') if swap else ('left','right')
            K1,D1=scaled(calibration[a],size);K2,D2=scaled(calibration[b],size)
            r,t=(R.T,-R.T@T) if inverse else (R,T)
            R1,R2,P1,P2,Q=cv2.fisheye.stereoRectify(K1,D1,K2,D2,size,r,t,
                flags=cv2.CALIB_ZERO_DISPARITY,newImageSize=size,balance=0,fov_scale=1)
            u=cv2.fisheye.undistortPoints(p1,K1,D1,R=R1,P=P1).reshape(-1,2)
            v=cv2.fisheye.undistortPoints(p2,K2,D2,R=R2,P=P2).reshape(-1,2)
            dy=np.abs(u[:,1]-v[:,1])
            xyz=cv2.triangulatePoints(P1,P2,u.T,v.T)
            z=xyz[2]/xyz[3]
            key=f'{a}_{b}_'+('inverse' if inverse else 'stored')
            row={'id':key,'head_left_eeprom_eye':a,'head_right_eeprom_eye':b,
                 'invert_stored_transform':inverse,'feature_matches':len(matches),
                 'epipolar_median_px':float(np.median(dy)),
                 'epipolar_p90_px':float(np.quantile(dy,.9)),
                 'epipolar_below_2px_fraction':float(np.mean(dy<2)),
                 'positive_depth_fraction':float(np.mean(np.isfinite(z)&(z>0))),
                 'topic_right_from_topic_left':{'rotation_matrix_rows':r.tolist(),'translation_m':t.tolist()}}
            row['passes_image_check']=(row['epipolar_median_px']<1.5 and row['epipolar_p90_px']<5
                and row['epipolar_below_2px_fraction']>.65 and row['positive_depth_fraction']>.9)
            candidates.append(row)
            matrices[key]=(K1,D1,K2,D2,R1,R2,P1,P2,Q)
    passing=[r for r in candidates if r['passes_image_check']]
    if len(passing)!=1:
        raise ValueError('Image check did not uniquely resolve stereo mapping: '+json.dumps(candidates))
    return candidates,passing[0],matrices[passing[0]['id']]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture',type=Path,required=True)
    parser.add_argument('--calibration',type=Path,default=ROOT/'config/calibration/gmsl_factory/calibration.json')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():
        raise SystemExit('Use a new output directory')
    capture=json.loads((args.capture/'manifest.json').read_text())
    modules=json.loads(args.calibration.read_text())['modules']
    stereo=[m for m in modules.values() if m['stereo'] is not None]
    if len(stereo)!=1:
        raise ValueError('Expected exactly one S56 stereo module')
    factory=stereo[0]
    l=decoded_packets(args.capture,capture['views']['head_left'])
    r=decoded_packets(args.capture,capture['views']['head_right'])
    pairs=[(abs(a['timestamp_ns']-b['timestamp_ns']),a,b) for a in l for b in r]
    skew,a,b=min(pairs,key=lambda p:p[0])
    if skew>20_000_000:
        raise ValueError('No stereo pair within 20 ms of source timestamps')
    args.output.mkdir(parents=True)
    images={}
    for slot,frame in [('head_left',a),('head_right',b)]:
        delivered=extract(args.capture,capture['views'][slot],frame,args.output/(slot+'_source.png'))
        # Applied/live configuration documents flip_method=2 on both head streams.
        images[slot]=cv2.rotate(delivered,cv2.ROTATE_180)
    size=(images['head_left'].shape[1],images['head_left'].shape[0])
    if images['head_right'].shape!=images['head_left'].shape or size!=(1280,720):
        raise ValueError('Unexpected captured stream dimensions')
    candidates,winner,matrices=evaluate(images['head_left'],images['head_right'],factory,size)
    K1,D1,K2,D2,R1,R2,P1,P2,Q=matrices
    rectified=[]
    for slot,K,D,R,P in [('head_left',K1,D1,R1,P1),('head_right',K2,D2,R2,P2)]:
        mx,my=cv2.fisheye.initUndistortRectifyMap(K,D,R,P,size,cv2.CV_32FC1)
        image=cv2.remap(images[slot],mx,my,cv2.INTER_LINEAR)
        cv2.imwrite(str(args.output/(slot+'_rectified.png')),image)
        rectified.append(cv2.rotate(image,cv2.ROTATE_180))
    canvas=np.hstack(rectified)
    for y in range(30,720,60):cv2.line(canvas,(0,y),(2559,y),(30,210,30),1)
    cv2.imwrite(str(args.output/'stereo_rectified_preview.jpg'),canvas)
    view_intrinsics={}
    bindings={'head_left':(factory['serial'],winner['head_left_eeprom_eye']),
              'head_right':(factory['serial'],winner['head_right_eeprom_eye']),
              # Argus placement and device-tree records bind sensor 2/3 to video14/15.
              'wrist_left':('H130M-I08205664','left'),'wrist_right':('H130M-I08205515','left')}
    previews=[]
    for slot,(serial,eye) in bindings.items():
        intr=modules[serial][eye]
        flip=2 if slot.startswith('head') else 0
        if slot.startswith('head'):
            native=images[slot]
        else:
            delivered=cv2.imread(str(args.capture/capture['views'][slot]['image_file']))
            native=delivered
        if native is None or native.shape[:2]!=(720,1280):
            raise ValueError('Missing or invalid image: '+slot)
        K,D=scaled(intr,size)
        if intr['distortion_model']=='equidistant':
            outK=cv2.fisheye.estimateNewCameraMatrixForUndistortRectify(K,D,size,np.eye(3),balance=.15)
            maps=cv2.fisheye.initUndistortRectifyMap(K,D,np.eye(3),outK,size,cv2.CV_32FC1)
        else:
            outK,_=cv2.getOptimalNewCameraMatrix(K,D,size,.15,size)
            maps=cv2.initUndistortRectifyMap(K,D,np.eye(3),outK,size,cv2.CV_32FC1)
        result=cv2.remap(native,*maps,cv2.INTER_LINEAR)
        if flip==2:result=cv2.rotate(result,cv2.ROTATE_180)
        cv2.imwrite(str(args.output/(slot+'_undistorted.jpg')),result)
        cv2.putText(result,slot,(16,32),cv2.FONT_HERSHEY_SIMPLEX,.8,(0,220,0),2)
        previews.append(cv2.resize(result,(640,360)))
        view_intrinsics[slot]={'device_serial':serial,'eeprom_eye':eye,'native_intrinsics':intr,
                              'scaled_K_before_flip':K.tolist(),'flip_method':flip,
                              'image_size':list(size),'undistorted_K_before_flip':outK.tolist(),
                              'camera_to_robot_extrinsics':None}
    cv2.imwrite(str(args.output/'four_views_undistorted.jpg'),np.vstack([np.hstack(previews[:2]),np.hstack(previews[2:])]))
    report={'ok':True,'source_capture':str(args.capture),'source_calibration':str(args.calibration),
            'method':'fixed factory calibration only; no fitted intrinsics/extrinsics',
            'source_timestamp_skew_ns':skew,'exposure_synchronization_verified':False,
            'chosen_frames':{'head_left':a,'head_right':b},'candidates':candidates,'selected':winner,
            'views':view_intrinsics,'rectification':{k:v.tolist() for k,v in
                [('R1',R1),('R2',R2),('P1',P1),('P2',P2),('Q',Q)]},
            'rectified_image_orientation':'native_sensor; preview rotated 180 degrees for display',
            'camera_to_robot_extrinsics':None,'metric_depth_accuracy_verified':False}
    (args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps({'ok':True,'source_skew_ms':skew/1e6,'selected':winner,'output':str(args.output)}))


if __name__=='__main__':
    main()
