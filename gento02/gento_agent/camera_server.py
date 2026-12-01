"""Read existing native Jazzy camera topics and serve bounded GOP snapshots."""
import argparse
import hmac
import json
import os
from pathlib import Path
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .camera_cache import CAMERAS, CameraCache
from .control import ControlError, require


def main():
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from foxglove_msgs.msg import CompressedVideo

    parser = argparse.ArgumentParser()
    parser.add_argument('--token-file', type=Path, required=True)
    parser.add_argument('--port', type=int, default=18766)
    args = parser.parse_args()
    token = args.token_file.read_text().strip()
    require(len(token) >= 32, 'invalid_token', 'A deployment token is required')
    cache = CameraCache()
    rclpy.init(args=[])
    node = rclpy.create_node('gento02_camera_reader', enable_rosout=False, start_parameter_services=False)

    def receive(msg, camera):
        stamp = msg.timestamp.sec * 10**9 + msg.timestamp.nanosec
        age = (node.get_clock().now().nanoseconds-stamp)/1e9
        cache.ingest(camera, bytes(msg.data), stamp, source_age_s=age, format=msg.format)

    subscriptions = [node.create_subscription(CompressedVideo, topic,
        lambda msg, camera=name: receive(msg, camera), qos_profile_sensor_data)
        for name, topic in CAMERAS.items()]
    executor = rclpy.executors.SingleThreadedExecutor()
    executor.add_node(node)
    thread = threading.Thread(target=executor.spin, daemon=True)
    thread.start()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token):
                self.send_error(401)
                return
            try:
                parsed = urlparse(self.path)
                require(parsed.path in ('/status', '/frames'), 'unknown_method', 'Unknown camera route')
                names = parse_qs(parsed.query).get('camera', list(CAMERAS))
                value = cache.snapshot(names, include_data=parsed.path == '/frames')
                result = {'ok': True, 'views': value, 'motion_commands_sent': 0}
            except ControlError as exc:
                result = {'ok': False, 'error': exc.payload()}
            payload = json.dumps(result, allow_nan=False).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.timeout = .2
    closed = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: closed.set())
    signal.signal(signal.SIGINT, lambda *_: closed.set())
    (args.token_file.parent / 'camera.pid').write_text(str(os.getpid()))
    print(json.dumps({'camera_reader_ready': True, 'port': args.port, 'motion_commands_sent': 0}), flush=True)
    try:
        while not closed.is_set():
            server.handle_request()
    finally:
        server.server_close()
        executor.shutdown(timeout_sec=2)
        thread.join(2)
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
