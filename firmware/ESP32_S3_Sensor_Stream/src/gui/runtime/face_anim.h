#ifndef SMARTHOME_FACE_ANIM_H
#define SMARTHOME_FACE_ANIM_H

#include <stdbool.h>
#include <lvgl.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    FACE_IDLE = 0,
    FACE_LISTENING,
    FACE_THINKING,
    FACE_SPEAKING,
    FACE_HAPPY,
    FACE_CONFUSED,
    FACE_STATE_COUNT
} face_state_t;

/* Call all functions from the LVGL task (or while holding its UI lock).
 * Initialize after ui_init() with objects.face_animation.
 * Call deinit before deleting/recreating the main screen. No busy waits. */
bool face_anim_init(lv_obj_t *animation_image);
bool face_anim_set_state(face_state_t state);
face_state_t face_anim_get_state(void);
void face_anim_deinit(void);

/* Optional UI-only demonstration; never reads audio or controls hardware. */
void face_anim_demo_start(void);
void face_anim_demo_stop(void);

#ifdef __cplusplus
}
#endif
#endif
