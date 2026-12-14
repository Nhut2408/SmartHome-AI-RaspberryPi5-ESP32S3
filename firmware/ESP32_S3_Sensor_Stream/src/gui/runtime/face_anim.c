#include "face_anim.h"
#include "face_sequences.h"

typedef struct {
    lv_obj_t *object;
    lv_timer_t *demo;
    face_state_t current;
    face_state_t requested;
    bool transitioning;
} face_context_t;

static face_context_t face = { .current = FACE_STATE_COUNT };

static bool object_alive(void) {
    return face.object && lv_obj_is_valid(face.object);
}

static void opacity_cb(void *context, int32_t value) {
    face_context_t *f = context;
    if (f->object && lv_obj_is_valid(f->object)) {
        lv_obj_set_style_opa(f->object, (lv_opa_t)value, LV_PART_MAIN);
    }
}

static void fade(int32_t from, int32_t to, uint32_t milliseconds, lv_anim_ready_cb_t ready) {
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, &face);
    lv_anim_set_exec_cb(&a, opacity_cb);
    lv_anim_set_values(&a, from, to);
    lv_anim_set_time(&a, milliseconds);
    lv_anim_set_path_cb(&a, lv_anim_path_ease_in_out);
    lv_anim_set_ready_cb(&a, ready);
    lv_anim_start(&a);
}

static void apply_state(face_state_t state) {
    const face_sequence_t *sequence = &face_sequences[state];
    /* Stops the old frame player; fade animation has a different target (&face). */
    lv_anim_del(face.object, NULL);
    lv_animimg_set_src(face.object, (const void **)sequence->images, sequence->count);
    lv_img_set_src(face.object, sequence->images[0]);
    lv_obj_set_style_img_recolor(face.object, lv_color_hex(sequence->color), LV_PART_MAIN);
    lv_obj_set_style_img_recolor_opa(face.object, LV_OPA_COVER, LV_PART_MAIN);
    lv_animimg_set_duration(face.object, sequence->duration_ms);
    lv_animimg_set_repeat_count(face.object, LV_ANIM_REPEAT_INFINITE);
    lv_animimg_start(face.object);
    face.current = state;
}

static void fade_in_finished(lv_anim_t *a) {
    (void)a;
    face.transitioning = false;
    if (object_alive() && face.requested != face.current) {
        (void)face_anim_set_state(face.requested);
    }
}

static void fade_out_finished(lv_anim_t *a) {
    (void)a;
    if (!object_alive()) {
        face.transitioning = false;
        return;
    }
    /* Coalesce rapid requests: use the latest requested state, not a stale one. */
    apply_state(face.requested);
    fade(LV_OPA_TRANSP, LV_OPA_COVER, 130, fade_in_finished);
}

bool face_anim_init(lv_obj_t *animation_image) {
    if (!animation_image || !lv_obj_is_valid(animation_image) ||
        !lv_obj_check_type(animation_image, &lv_animimg_class)) {
        return false;
    }
    face_anim_deinit();
    face.object = animation_image;
    face.requested = FACE_IDLE;
    apply_state(FACE_IDLE);
    lv_obj_set_style_opa(face.object, LV_OPA_COVER, LV_PART_MAIN);
    return true;
}

bool face_anim_set_state(face_state_t state) {
    if ((unsigned)state >= FACE_STATE_COUNT || !object_alive()) {
        return false;
    }
    face.requested = state;
    if (face.transitioning || state == face.current) {
        return true;
    }
    face.transitioning = true;
    fade(lv_obj_get_style_opa(face.object, LV_PART_MAIN), LV_OPA_TRANSP, 90, fade_out_finished);
    return true;
}

face_state_t face_anim_get_state(void) {
    return object_alive() ? face.current : FACE_STATE_COUNT;
}

void face_anim_demo_stop(void) {
    if (face.demo) {
        lv_timer_del(face.demo);
        face.demo = NULL;
    }
}

static void demo_cb(lv_timer_t *timer) {
    (void)timer;
    if (!object_alive()) {
        face_anim_demo_stop();
        return;
    }
    face_state_t next = (face_state_t)((face.requested + 1) % FACE_STATE_COUNT);
    (void)face_anim_set_state(next);
}

void face_anim_demo_start(void) {
    if (object_alive() && !face.demo) {
        face.demo = lv_timer_create(demo_cb, 2800, NULL);
    }
}

void face_anim_deinit(void) {
    face_anim_demo_stop();
    lv_anim_del(&face, opacity_cb);
    if (object_alive()) {
        lv_anim_del(face.object, NULL);
    }
    face.object = NULL;
    face.current = FACE_STATE_COUNT;
    face.requested = FACE_IDLE;
    face.transitioning = false;
}
