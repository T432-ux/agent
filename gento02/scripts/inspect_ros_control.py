#!/usr/bin/env python3
"""Read-only diagnostic for the live command mux, without ros2 daemon discovery."""
import json
import time
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rcl_interfaces.srv import GetParameters
from marvin_msgs.msg import JointcmdArm, JointcmdBody, JointcmdHead, Jointfeedback
from std_msgs.msg import Int32
from rosidl_runtime_py.convert import message_to_ordereddict

rclpy.init()
node = Node('gento02_control_inspector')
counts, last = {}, {}
def callback(topic, message):
    counts[topic] = counts.get(topic, 0) + 1
    last[topic] = message_to_ordereddict(message)

for suffix, cls in [('A', JointcmdArm), ('body', JointcmdBody), ('head', JointcmdHead)]:
    for prefix in ('/tj/control/user/joint_cmd_', '/tj/control/joint_cmd_'):
        topic = prefix + suffix
        node.create_subscription(cls, topic, lambda m, t=topic: callback(t, m), qos_profile_sensor_data)
client = node.create_client(GetParameters, '/tj/joint_cmd_mux/get_parameters')
node.create_subscription(Jointfeedback, '/tj/info/joint_feedback', lambda m: callback('/tj/info/joint_feedback', m), qos_profile_sensor_data)
request = GetParameters.Request()
request.names = ['source_names', 'source_prefixes', 'active_source', 'feedback_timeout', 'blend_duration',
                 'require_head', 'require_body', 'enable_head', 'enable_body', 'output_prefix']
future = client.call_async(request)
deadline = time.monotonic() + 12
while time.monotonic() < deadline:
    rclpy.spin_once(node, timeout_sec=.05)
result = {'counts': counts, 'last': last, 'parameter_names': request.names,
          'parameters': message_to_ordereddict(future.result()) if future.done() else 'timeout'}
print(json.dumps(result, indent=2))
node.destroy_node()
rclpy.shutdown()
