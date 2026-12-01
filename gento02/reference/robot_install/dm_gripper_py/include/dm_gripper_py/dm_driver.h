#ifndef DM_GRIPPER_PY__DM_DRIVER_H_
#define DM_GRIPPER_PY__DM_DRIVER_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct
{
  float position;
  float velocity;
  float torque;
  uint8_t error;
  uint8_t mos_temperature;
  uint8_t motor_temperature;
  bool received;
} dm_motor_state_t;

typedef struct
{
  int fd;
  uint32_t slave_id;
  uint32_t master_id;
  dm_motor_state_t state;
} dm_channel_t;

uint16_t dm_float_to_uint(float value, float minimum, float maximum, unsigned bits);
float dm_uint_to_float(uint16_t value, float minimum, float maximum, unsigned bits);

void dm_encode_mit(
  float position, float velocity, float kp, float kd, float torque,
  uint8_t payload[8]);

bool dm_decode_feedback(
  uint32_t can_id, const uint8_t payload[8], uint32_t slave_id,
  uint32_t master_id, dm_motor_state_t * state);

int dm_channel_open(
  dm_channel_t * channel, const char * interface_name,
  uint32_t slave_id, uint32_t master_id);
void dm_channel_close(dm_channel_t * channel);
int dm_channel_send_mit(
  dm_channel_t * channel, float position, float velocity,
  float kp, float kd, float torque);
int dm_channel_send_command(dm_channel_t * channel, uint8_t command);
int dm_channel_receive(dm_channel_t * channel, size_t max_frames);

#ifdef __cplusplus
}
#endif

#endif  // DM_GRIPPER_PY__DM_DRIVER_H_
