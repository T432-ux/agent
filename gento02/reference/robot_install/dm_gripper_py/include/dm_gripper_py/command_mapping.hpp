#ifndef DM_GRIPPER_PY__COMMAND_MAPPING_HPP_
#define DM_GRIPPER_PY__COMMAND_MAPPING_HPP_

#include <algorithm>

namespace dm_gripper
{
inline double map_command(
  const double value, const double minimum, const double maximum, const bool inverted)
{
  const double normalized = std::clamp(value, 0.0, 1.0);
  const double progress = inverted ? 1.0 - normalized : normalized;
  return minimum + progress * (maximum - minimum);
}
}  // namespace dm_gripper

#endif  // DM_GRIPPER_PY__COMMAND_MAPPING_HPP_
