// Finite capture using the robot's installed official librealsense API.
#include <librealsense2/rs.hpp>
#include <fstream>
#include <iostream>
#include <iomanip>
#include <string>
#include <chrono>
#include <cmath>

void intrinsic(std::ostream &out, const rs2_intrinsics &k) {
  out << "{\"width\":" << k.width << ",\"height\":" << k.height
      << ",\"fx\":" << k.fx << ",\"fy\":" << k.fy
      << ",\"cx\":" << k.ppx << ",\"cy\":" << k.ppy
      << ",\"distortion_model\":" << int(k.model) << ",\"coeffs\":[";
  for (int i=0;i<5;++i) { if(i) out << ','; out << k.coeffs[i]; }
  out << "]}";
}

void save(const std::string &path, const rs2::video_frame &frame, int pixel_bytes) {
  std::ofstream out(path, std::ios::binary);
  const auto *data = static_cast<const char *>(frame.get_data());
  for (int row=0; row<frame.get_height(); ++row)
    out.write(data+row*frame.get_stride_in_bytes(), frame.get_width()*pixel_bytes);
  if (!out) throw std::runtime_error("Cannot save frame");
}

int main(int argc, char **argv) {
  if (argc != 3) return 2;
  try {
    rs2::context context("{\"dds\":{\"enabled\":false}}");
    rs2::pipeline pipeline(context);
    rs2::config config;
    config.enable_device(argv[1]);
    config.enable_stream(RS2_STREAM_DEPTH, 848, 480, RS2_FORMAT_Z16, 30);
    config.enable_stream(RS2_STREAM_COLOR, 1280, 720, RS2_FORMAT_RGB8, 30);
    auto profile = pipeline.start(config);
    rs2::frameset frames;
    for (int i=0;i<30;++i) frames = pipeline.wait_for_frames(5000);
    auto raw_depth = frames.get_depth_frame();
    auto color = frames.get_color_frame();
    const double robot_unix_ms = std::chrono::duration<double, std::milli>(
      std::chrono::system_clock::now().time_since_epoch()).count();
    const auto domain = color.get_frame_timestamp_domain();
    if (domain != raw_depth.get_frame_timestamp_domain() ||
        (domain != RS2_TIMESTAMP_DOMAIN_SYSTEM_TIME && domain != RS2_TIMESTAMP_DOMAIN_GLOBAL_TIME))
      throw std::runtime_error("No shared host timestamp domain for RGB and depth");
    const double pair_delta_ms = std::abs(color.get_timestamp()-raw_depth.get_timestamp());
    const double age_s = (robot_unix_ms-std::min(color.get_timestamp(), raw_depth.get_timestamp()))/1000.;
    if (pair_delta_ms > 40. || age_s < -.1 || age_s > 1.)
      throw std::runtime_error("RGB-D pair is stale or separated by more than 40 ms");
    rs2::align align(RS2_STREAM_COLOR);
    auto aligned = align.process(frames).as<rs2::frameset>();
    auto depth = aligned.get_depth_frame();
    const std::string dir = argv[2];
    save(dir+"/color.rgb", color, 3);
    save(dir+"/depth_raw.z16", raw_depth, 2);
    save(dir+"/depth_aligned.z16", depth, 2);
    auto raw_profile = raw_depth.get_profile().as<rs2::video_stream_profile>();
    auto color_profile = color.get_profile().as<rs2::video_stream_profile>();
    auto extrinsic = raw_profile.get_extrinsics_to(color_profile);
    std::ofstream out(dir+"/metadata.json"); out << std::setprecision(17);
    out << "{\"serial\":\"" << profile.get_device().get_info(RS2_CAMERA_INFO_SERIAL_NUMBER)
        << "\",\"depth_scale_m_per_unit\":" << raw_depth.get_units()
        << ",\"color_timestamp_ms\":" << color.get_timestamp()
        << ",\"depth_timestamp_ms\":" << raw_depth.get_timestamp()
        << ",\"color_timestamp_domain\":" << int(color.get_frame_timestamp_domain())
        << ",\"depth_timestamp_domain\":" << int(raw_depth.get_frame_timestamp_domain())
        << ",\"color_frame_number\":" << color.get_frame_number()
        << ",\"depth_frame_number\":" << raw_depth.get_frame_number()
        << ",\"pair_delta_ms\":" << pair_delta_ms
        << ",\"oldest_frame_age_s_at_capture\":" << std::max(0., age_s)
        << ",\"robot_unix_ms_at_capture\":" << robot_unix_ms
        << ",\"raw_depth_intrinsics\":"; intrinsic(out, raw_profile.get_intrinsics());
    out << ",\"color_intrinsics\":"; intrinsic(out, color_profile.get_intrinsics());
    out << ",\"aligned_depth_intrinsics\":"; intrinsic(out, depth.get_profile().as<rs2::video_stream_profile>().get_intrinsics());
    out << ",\"depth_to_color_rotation_column_major\":[";
    for(int i=0;i<9;++i) {if(i)out<<',';out<<extrinsic.rotation[i];}
    out << "],\"depth_to_color_translation_m\":[";
    for(int i=0;i<3;++i) {if(i)out<<',';out<<extrinsic.translation[i];}
    out << "],\"alignment\":\"official rs2::align to this device color sensor\","
           "\"camera_to_robot_extrinsics_verified\":false,\"metric_accuracy_verified\":false}";
    out.close();
    if (!out) throw std::runtime_error("Cannot save RGB-D metadata");
    pipeline.stop();
    std::cout << "Capture complete; pipeline stopped" << std::endl;
  } catch (const std::exception &error) {
    std::cerr << error.what() << std::endl;
    return 1;
  }
  return 0;
}
