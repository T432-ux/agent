// Only serializes finite joint targets supplied by the supervised bridge.
// No SDK connection, mode change, automatic trajectory, or cached replay.
#include <rclcpp/rclcpp.hpp>
#include <marvin_msgs/msg/jointcmd_arm.hpp>
#include <marvin_msgs/msg/jointcmd_body.hpp>
#include <marvin_msgs/msg/jointcmd_head.hpp>
#include <marvin_msgs/srv/int.hpp>
#include <std_msgs/msg/int32.hpp>
#include <std_msgs/msg/float32.hpp>
#include <cstring>
#include <atomic>
#include <mutex>
#include <array>
#include <cmath>
#include <iostream>
#include <sstream>
#include <string>
#include <thread>

int main(int argc, char **argv) {
  rclcpp::init(argc, argv);
  auto node = std::make_shared<rclcpp::Node>("gento_agent_writer", "/tj");
  auto qos = rclcpp::QoS(1).best_effort();
  auto left = node->create_publisher<marvin_msgs::msg::JointcmdArm>("control/user/joint_cmd_A", qos);
  auto right = node->create_publisher<marvin_msgs::msg::JointcmdArm>("control/user/joint_cmd_B", qos);
  auto body = node->create_publisher<marvin_msgs::msg::JointcmdBody>("control/user/joint_cmd_body", qos);
  auto head = node->create_publisher<marvin_msgs::msg::JointcmdHead>("control/user/joint_cmd_head", qos);
  std::array<rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr, 2> grippers;
  std::array<rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr, 2> grip_subs;
  std::atomic<unsigned long> external_gripper_sequence{0};
  auto seconds = []() { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); };
  std::atomic<double> last_external_gripper{seconds()};
  for (int side = 0; side < 2; ++side) {
    const std::string topic = side == 0 ? "control/gripperValueL" : "control/gripperValueR";
    grippers[side] = node->create_publisher<std_msgs::msg::Float32>(topic, rclcpp::QoS(1).reliable());
    grip_subs[side] = node->create_subscription<std_msgs::msg::Float32>(topic, rclcpp::QoS(10).reliable(),
      [&, side](std_msgs::msg::Float32::ConstSharedPtr, const rclcpp::MessageInfo &info) {
        const auto ours = grippers[side]->get_gid();
        const auto other = info.get_rmw_message_info().publisher_gid;
        if (std::memcmp(ours.data, other.data, RMW_GID_STORAGE_SIZE) != 0) {
          ++external_gripper_sequence; last_external_gripper = seconds();
        }
      });
  }
  std::atomic<int> input_mode{-99};
  std::mutex output;
  auto sub = node->create_subscription<std_msgs::msg::Int32>("control/input_mode",
    rclcpp::QoS(1).reliable().transient_local(), [&input_mode](std_msgs::msg::Int32::ConstSharedPtr msg) { input_mode = msg->data; });
  auto client = node->create_client<marvin_msgs::srv::Int>("control/set_input");
  auto timer = node->create_wall_timer(std::chrono::milliseconds(80), [&]() {
    std::lock_guard<std::mutex> guard(output);
    std::cout << "STATE " << input_mode.load() << " " << client->service_is_ready() << std::endl;
    std::cout << "GRIP_STATE " << external_gripper_sequence.load() << " " << seconds()-last_external_gripper.load() << std::endl;
  });
  std::cout << "WRITER_READY" << std::endl;
  std::thread spin([&]() { rclcpp::spin(node); });
  std::string line;
  while (rclcpp::ok() && std::getline(std::cin, line)) {
    std::array<double, 22> values{};
    std::istringstream input(line);
    std::string kind;
    double sent_at = 0.;
    input >> kind >> sent_at;
    if (!std::isfinite(sent_at) || seconds()-sent_at < 0. || seconds()-sent_at > .15) {
      std::cerr << "Expired command frame" << std::endl; break;
    }
    if (kind == "GRIP") {
      int side = -1; double normalized = 0.;
      input >> side >> normalized;
      if (!input || side < 0 || side > 1 || !std::isfinite(normalized) || normalized < 0. || normalized > 1.) {
        std::cerr << "Invalid gripper command" << std::endl; break;
      }
      std_msgs::msg::Float32 msg; msg.data = normalized;
      grippers[side]->publish(msg);
      continue;
    }
    if (kind == "INPUT") {
      int id = 0, mode = -1;
      input >> id >> mode;
      bool success = false;
      int error = -999;
      if ((mode == 0 || mode == 3) && client->wait_for_service(std::chrono::milliseconds(500))) {
        auto request = std::make_shared<marvin_msgs::srv::Int::Request>();
        request->data = mode;
        auto future = client->async_send_request(request);
        if (future.wait_for(std::chrono::seconds(2)) == std::future_status::ready) {
          auto response = future.get(); success = response->success; error = response->error_code;
        }
      }
      std::lock_guard<std::mutex> guard(output);
      std::cout << "INPUT_RESULT " << id << " " << success << " " << error << std::endl;
      continue;
    }
    if (kind != "TARGET") { std::cerr << "Invalid command" << std::endl; break; }
    bool valid = true;
    for (auto &value : values) {
      if (!(input >> value) || !std::isfinite(value)) { valid = false; break; }
    }
    std::string extra;
    if (!valid || (input >> extra)) { std::cerr << "Invalid target frame" << std::endl; break; }
    marvin_msgs::msg::JointcmdArm a, b;
    marvin_msgs::msg::JointcmdBody torso;
    marvin_msgs::msg::JointcmdHead neck;
    const auto stamp = node->now();
    a.header.stamp = b.header.stamp = torso.header.stamp = neck.header.stamp = stamp;
    for (size_t i = 0; i < 7; ++i) { a.positions[i] = values[i]; b.positions[i] = values[7+i]; }
    for (size_t i = 0; i < 6; ++i) { torso.positions[i] = values[14+i]; }
    neck.positions[0] = values[20]; neck.positions[1] = values[21]; neck.positions[2] = 0.;
    left->publish(a); right->publish(b); body->publish(torso); head->publish(neck);
  }
  rclcpp::shutdown();
  spin.join();
  return 0;
}
