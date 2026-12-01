#!/bin/bash

listdevfile=`ls /dev/video*`
list=($listdevfile)
cameracount=${#list[*]}
if (( $cameracount==0 )); then
    echo "no camera detected"
    exit 1
fi

displayw=$(xrandr | grep current |awk -F ' |,' '{print $9}')
displayh=$(xrandr | grep current |awk -F ' |,' '{print $11}')
echo "display=$displayw x $displayh"

DISPLEFTB=70
DISPTOPB=30
xcwidth=$(expr $displayw - $DISPLEFTB)
xcheight=$(expr $displayh - $DISPTOPB)

match_count=0
for camera_dev in $listdevfile
do 
    len=$(expr length "$camera_dev")
    #echo ${len}
    if [ ${len} -gt 12 ];then
        continue
    fi
    #echo ${camera_dev}
    camera_type=`udevadm info --name=${camera_dev} --attribute-walk | grep ATTR{name} | awk -F " " '{print $2}'`
    if  [ -z "$camera_type" ];then
        continue
    fi    
    #echo $camera_type
    if [ "tj_shw5g" = $camera_type ] || [ "tj_s56" = $camera_type ]; then
        #echo "sensing s56 or shw5g camera"
        let match_count=match_count+1
    #else
    #    echo "unknown camera"
    fi
done
#echo $match_count

if [ ${match_count} -le 4 ] && [ ${match_count} -gt 1 ];then
    xcheight=$(expr $xcheight / 2)
elif [ ${match_count} -gt 4 ];then
    xcheight=$(expr $xcheight / 3)
fi
xcwidth=$(expr $xcheight \* 100 / 1984 \* 2560 / 100)
#echo "display format: $xcwidth*$xcheight"

gst_cmd="gst-launch-1.0 "
index=0
sen_id=0
for camera_dev in $listdevfile
do
    len=$(expr length "$camera_dev")
    if [ ${len} -gt 12 ];then
        continue;
    fi
    camera_type=`udevadm info --name=${camera_dev} --attribute-walk | grep ATTR{name} | awk -F " " '{print $2}'`
    if  [ -z "$camera_type" ]; then
        continue;
    fi    
    #echo $camera_type
    if [ "tj_shw5g" != $camera_type ] && [ "tj_s56" != $camera_type ]; then
        #echo "unknown camera"
        continue
    fi    

    if [ ${match_count} -le 4 ];then
        winx=$(expr $DISPLEFTB + $index % 2 \* $xcwidth)
        winy=$(expr $DISPTOPB + $index / 2 \* $xcheight)
        #echo "index:$index, winx: $winx, winy:$winy"
    else
        winx=$(expr $DISPLEFTB + $index % 3 \* $xcwidth)
        winy=$(expr $DISPTOPB + $index / 3 \* $xcheight)
        #echo "index:$index ,winx: $winx, winy:$winy"
    fi

    let index=index+1
    #sen_id=`echo "$camera_dev" | awk -F 'video' '{print $2}'`
    #echo "sen_id: $sen_id"
    #gst-launch-1.0 nvarguscamerasrc sensor-id=$sen_id aeantibanding=0 ! 'video/x-raw(memory:NVMM), width=(int)2560, height=(int)1984, framerate=30/1' ! nvvidconv ! "video/x-raw(memory:NVMM),width=${xcwidth},height=${xcheight}" ! nv3dsink window-x=$winx window-y=$winy &
    gst_cmd+="nvarguscamerasrc sensor-id=$sen_id aeantibanding=0 ! 'video/x-raw(memory:NVMM), width=(int)2560, height=(int)1984, framerate=30/1' ! nvvidconv ! \"video/x-raw(memory:NVMM),width=${xcwidth},height=${xcheight}\" ! nv3dsink window-x=$winx window-y=$winy "
    let sen_id=sen_id+1
    #sleep 0.5
done
gst_cmd+="&"
#echo $gst_cmd
eval "$gst_cmd"
