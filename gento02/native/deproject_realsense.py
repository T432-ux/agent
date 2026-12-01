"""Call the robot's installed librealsense deprojection, without opening a device."""
import ctypes as c
import json
import math
import sys


class Intrinsics(c.Structure):
    _fields_ = [('width', c.c_int), ('height', c.c_int), ('ppx', c.c_float),
                ('ppy', c.c_float), ('fx', c.c_float), ('fy', c.c_float),
                ('model', c.c_int), ('coeffs', c.c_float * 5)]


def deproject(value):
    k = value['intrinsics']
    pixel, depth = value['pixel'], value['depth_m']
    numbers = [k[n] for n in ('width', 'height', 'cx', 'cy', 'fx', 'fy')] + k['coeffs'] + pixel + [depth]
    if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in numbers):
        raise ValueError('Nonfinite projection input')
    if k['distortion_model'] not in (0, 2, 4) or len(k['coeffs']) != 5 or len(pixel) != 2:
        raise ValueError('Unsupported projection profile')
    if not (0 <= pixel[0] < k['width'] and 0 <= pixel[1] < k['height'] and depth > 0 and k['fx'] > 0 and k['fy'] > 0):
        raise ValueError('Pixel, focal length or depth outside bounds')
    intrinsics = Intrinsics(k['width'], k['height'], k['cx'], k['cy'], k['fx'], k['fy'],
                            k['distortion_model'], (c.c_float * 5)(*k['coeffs']))
    library = c.CDLL('/opt/ros/jazzy/lib/aarch64-linux-gnu/librealsense2.so')
    function = library.rs2_deproject_pixel_to_point
    function.argtypes = [c.POINTER(c.c_float), c.POINTER(Intrinsics), c.POINTER(c.c_float), c.c_float]
    function.restype = None
    output = (c.c_float * 3)()
    function(output, c.byref(intrinsics), (c.c_float * 2)(*pixel), depth)
    return {'position_m': list(output), 'implementation': 'installed librealsense rs2_deproject_pixel_to_point'}


if __name__ == '__main__':
    print(json.dumps(deproject(json.load(sys.stdin)), allow_nan=False))
