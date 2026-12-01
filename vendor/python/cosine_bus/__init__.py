import os
import sys

# 添加库路径
lib_path = os.path.join(os.path.dirname(__file__), 'lib')
if sys.platform == 'linux':
    os.environ['LD_LIBRARY_PATH'] = f"{lib_path}:{os.environ.get('LD_LIBRARY_PATH', '')}"

# 导入模块
try:
    from .lib.cosine_bus import *
except ImportError as e:
    print(f"导入错误: {e}")
    print(f"LD_LIBRARY_PATH: {os.environ.get('LD_LIBRARY_PATH')}")
    print(f"库目录内容: {os.listdir(lib_path)}")
