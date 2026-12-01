#pragma once

#include <memory>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

#include <Eigen/Core>
#include <pinocchio/multibody/data.hpp>
#include <pinocchio/multibody/geometry.hpp>
#include <pinocchio/multibody/model.hpp>
#include <pinocchio/spatial/se3.hpp>

namespace YAML
{
class Node;
}

namespace marvin_qp_controller
{

class QpControllerCore
{
public:
  struct Options
  {
    std::string package_path;
    std::string scene_file;
    std::string ik_tasks_file{"ik_tasks.yaml"};
    std::string collision_pairs_file;
    std::string velocity_limits_file;
    double dt{0.004};
    double posture_cost{0.5};
    double damping_cost{0.2};
    double kinetic_cost{1.0e-4};
    double qp_damping{1.0e-6};
    double collision_minimum_distance{0.005};
    double collision_detection_distance{0.15};
    std::string qp_solver{"daqp"};
  };

  struct StepResult
  {
    bool ok{false};
    std::vector<double> q;
  };

  explicit QpControllerCore(const Options & options);

  const pinocchio::Model & model() const { return model_; }
  const Eigen::VectorXd & q() const { return q_; }
  double dt() const { return options_.dt; }

  // Hold each frame task at its live placement, without applying the offset
  // used to convert external requests. CoM is retained unless explicitly
  // requested, so configured CoM objectives keep their startup semantics.
  void anchor_tasks_to_configuration(bool anchor_com_target = false);
  void anchor_named_task_to_configuration(const std::string & name);
  // world_target is the desired pose expressed in the world frame; relative_frame
  // tasks are automatically re-expressed against their own root's current pose.
  // Disable apply_offset when the target already uses the robot's task frame.
  bool set_named_task_target(
    const std::string & name, const pinocchio::SE3 & world_target, bool apply_offset = true);
  // Directly set a relative_frame task's target as a pose expressed in its root
  // frame (root -> frame). Unlike set_named_task_target this does NOT re-project
  // through the robot's current root FK pose, so the caller can supply the
  // *commanded* root->frame offset (e.g. torso_req^-1 * hand_req from an
  // IKRequest); the QP then hangs it off the live FK root every cycle,
  // decoupling it from how fast the root task itself is tracking. No-op (returns
  // false) for non-relative tasks.
  bool set_named_task_relative_target(
    const std::string & name, const pinocchio::SE3 & relative_target);
  // Task introspection for callers that need to reconstruct a relative task's
  // root reference from their own inputs. nullopt if the task is unknown.
  std::optional<std::string> task_root_name(const std::string & name) const;
  std::optional<std::string> task_frame_name(const std::string & name) const;
  bool sync_configuration_from_positions(const std::vector<double> & positions);
  void set_velocity_limit_scale(double scale);
  double joint_velocity_limit(int index) const;
  // index is a model velocity DoF and scale is in [0, 1].
  // Compose a per-joint engagement gain with the existing global/range limits.
  // Ramping the QP bound avoids a post-solve blend outrunning those limits.
  void set_joint_velocity_limit_scale(int index, double scale);
  // Locks the velocity DoFs [begin, end) at zero inside the QP. Gento models
  // order body joints, then head joints, then both arms, so the teleop
  // motion scopes map onto one contiguous range each: arms_only locks
  // [0, body+head), arms_head locks [0, body) and arms_body locks
  // [body, body+head). An empty range (end <= begin) clears the lock. Locked
  // joints hold the commanded q without adding latency to the arm targets.
  void set_locked_velocity_range(int begin, int end);
  // Independent joint holds, composed with the motion-scope range above.
  // Only masked joints are re-seeded; other joints retain their solver state.
  // mask and positions match the model's nv and nq respectively.
  void set_joint_hold_mask(
    const std::vector<bool> & mask, const std::vector<double> & positions);
  // Prefix convenience wrapper: locks [0, count).
  void set_locked_velocity_prefix(int count);
  // Scales the ordinary velocity limits of the DoFs [begin, end). This is
  // used to open body/head motion gradually when a locked range is released
  // while the arm velocity limits remain unchanged.
  void set_velocity_limit_range_scale(int begin, int end, double scale);
  // Prefix convenience wrapper: scales [0, count).
  void set_velocity_limit_prefix_scale(int count, double scale);
  // Scales the configured mechanical-energy costs for the first `count` DoFs
  // without changing the nominal values loaded from velocity_limits.json.
  void set_mechanical_energy_prefix_scale(int count, double scale);
  StepResult step();

  const Eigen::VectorXd & home_q() const { return home_q_; }

  // ZMP implied by the last successful step under the cart-table model
  // (z reported as 0); empty until two consecutive solves have run so a
  // COM-velocity difference exists.
  std::optional<Eigen::Vector3d> last_zmp() const;
  Eigen::Vector3d com_position() const { return data_.com[0]; }

private:
  struct FrameTask
  {
    std::string name;
    std::string type;
    std::string frame_name;
    std::string root_name;
    double position_cost{0.0};
    double orientation_cost{0.0};
    double lm_damping{1.0};
    bool relative{false};
    bool com{false};
    pinocchio::FrameIndex frame_id{0};
    pinocchio::FrameIndex root_id{0};
    pinocchio::SE3 offset{pinocchio::SE3::Identity()};
    pinocchio::SE3 target{pinocchio::SE3::Identity()};
    Eigen::Vector3d com_target{Eigen::Vector3d::Zero()};
    Eigen::Vector3d com_cost{Eigen::Vector3d::Zero()};
  };

  struct CollisionPairGroups
  {
    std::vector<std::pair<std::vector<std::string>, std::vector<std::string>>> groups;
  };

  void load_model();
  void load_tasks();
  void load_com_constraint(const YAML::Node & node);
  void load_limits();
  void load_velocity_limits(const std::string & path);
  // Parses a {joint_name: value} JSON object at `path`[`key`] into a per-nv
  // vector, expanding each joint's value across its idx_v..idx_v+nv range.
  // Shared by velocity_limits / smoothing_costs.
  void load_joint_indexed_values(
    const std::string & path, const std::string & key, std::vector<double> & out);
  CollisionPairGroups load_collision_pair_groups(const std::string & path);
  void update_kinematics();
  std::optional<pinocchio::FrameIndex> frame_id(const std::string & name);
  pinocchio::SE3 current_task_placement(const FrameTask & task) const;
  Eigen::MatrixXd frame_jacobian(pinocchio::FrameIndex frame_id);
  void add_least_squares(
    Eigen::MatrixXd & H, Eigen::VectorXd & g, const Eigen::MatrixXd & J,
    const Eigen::VectorXd & desired, const Eigen::VectorXd & weights);
  void add_frame_task(FrameTask & task, Eigen::MatrixXd & H, Eigen::VectorXd & g);
  Eigen::Matrix<double, 3, Eigen::Dynamic> point_jacobian(
    const pinocchio::GeometryObject & object, const Eigen::Vector3d & world_point);
  void build_constraints(Eigen::MatrixXd & CI, Eigen::VectorXd & ci0);
  template<typename AddConstraint>
  void add_collision_constraints(AddConstraint add_constraint);
  template<typename AddConstraint>
  void add_com_constraints(AddConstraint add_constraint);
  void update_com_velocity_state(const Eigen::VectorXd & v);
  void reset_com_velocity_state();
  bool solve_qp(Eigen::VectorXd & v);
  bool solve_qp_daqp(
    Eigen::MatrixXd & H, Eigen::VectorXd & g,
    const Eigen::MatrixXd & CI, const Eigen::VectorXd & ci0, Eigen::VectorXd & v);

  Options options_;
  bool warned_unknown_solver_ = false;
  pinocchio::Model model_;
  pinocchio::Data data_{model_};
  pinocchio::GeometryModel collision_model_;
  std::unique_ptr<pinocchio::GeometryData> collision_data_;
  Eigen::VectorXd q_;
  Eigen::VectorXd q_posture_;
  std::vector<FrameTask> tasks_;
  std::unordered_map<std::string, std::size_t> task_by_name_;
  std::vector<double> velocity_limits_;
  std::vector<double> joint_velocity_limit_scales_;
  // Half-open DoF range [begin, end) held at v == 0; empty when end <= begin.
  int locked_velocity_begin_{0};
  int locked_velocity_end_{0};
  std::vector<bool> joint_hold_mask_;
  // Half-open DoF range whose velocity limits are multiplied by
  // velocity_limit_range_scale_ (unlock transitions); empty when end <= begin.
  int velocity_limit_scaled_begin_{0};
  int velocity_limit_scaled_end_{0};
  double velocity_limit_range_scale_{1.0};
  // Previous QP velocity solution (nv), used to penalize joint acceleration
  // (Delta v) between control cycles; zeroed on any configuration re-seed or
  // solve failure.
  Eigen::VectorXd v_prev_;
  // Per-joint soft Delta-v penalty weight w (squared when applied like every
  // other cost); 0 disables. Pulls v toward v_prev_ in the QP objective.
  std::vector<double> acceleration_smoothing_costs_;
  // Per-joint mechanical (kinetic) energy penalty weight; 0 disables. Applied as
  // w_i * M(i,i) / dt^2 on the QP diagonal -- the per-joint generalization of
  // the scalar options_.kinetic_cost (same inertia weighting and 1/dt^2 scaling,
  // not squared). Lets the body/waist joints be made far more expensive to move
  // than the arms so redundancy resolution keeps the torso still while the hands
  // track.
  std::vector<double> mechanical_energy_costs_;
  std::vector<double> nominal_mechanical_energy_costs_;
  double velocity_limit_scale_{1.0};
  Eigen::VectorXd home_q_;
  bool com_constraint_enabled_{false};
  // Convex polygon in world xy, counter-clockwise; normals point inward.
  std::vector<Eigen::Vector2d> com_polygon_;
  std::vector<Eigen::Vector2d> com_edge_normals_;
  double com_constraint_margin_{0.0};
  double com_recovery_speed_{0.05};
  // kCom keeps the COM projection inside the polygon (legacy, position level);
  // kZmp additionally bounds the ZMP (cart-table model, COM acceleration from
  // differencing consecutive QP solutions) to the same polygon.
  enum class ComConstraintMode { kCom, kZmp };
  ComConstraintMode com_constraint_mode_{ComConstraintMode::kCom};
  // Low-pass cutoff for the COM velocity fed to the ZMP model; 0 disables.
  double zmp_velocity_filter_hz_{0.0};
  // COM xy velocity implied by the previous QP solution (filtered). Invalid
  // after any re-seed / solve failure so the next cycle falls back to the
  // position-level COM row instead of differencing across a teleport.
  Eigen::Vector2d com_vel_prev_{Eigen::Vector2d::Zero()};
  bool com_vel_prev_valid_{false};
  // COM jacobian at the configuration of the last update_kinematics(); shared
  // by the COM task, the support-polygon constraint and the post-step ZMP
  // evaluation. Only filled when a COM task or constraint exists.
  Eigen::MatrixXd com_jacobian_;
  bool com_kinematics_needed_{false};
  Eigen::Vector2d last_zmp_{Eigen::Vector2d::Zero()};
  bool last_zmp_valid_{false};
};

std::string resolve_qp_config_path(
  const std::string & package_path, const std::string & filename, const std::string & subdir = "");

std::string resolve_pinocchio_mjcf_model_file(const std::string & mjcf_file);

}  // namespace marvin_qp_controller
