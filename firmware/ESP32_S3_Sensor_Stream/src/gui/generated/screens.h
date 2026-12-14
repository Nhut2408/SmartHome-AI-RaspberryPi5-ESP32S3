#ifndef EEZ_LVGL_UI_SCREENS_H
#define EEZ_LVGL_UI_SCREENS_H

#include <lvgl.h>

#ifdef __cplusplus
extern "C" {
#endif

// Screens

enum ScreensEnum {
    _SCREEN_ID_FIRST = 1,
    SCREEN_ID_MAIN = 1,
    SCREEN_ID_FACE_EXPRESSIONS = 2,
    _SCREEN_ID_LAST = 2
};

typedef struct _objects_t {
    lv_obj_t *main;
    lv_obj_t *face_expressions;
    lv_obj_t *header;
    lv_obj_t *time;
    lv_obj_t *connection;
    lv_obj_t *university_badge;
    lv_obj_t *university_logo;
    lv_obj_t *header_divider;
    lv_obj_t *face;
    lv_obj_t *face_animation;
    lv_obj_t *conversation;
    lv_obj_t *wake_dot;
    lv_obj_t *user_text;
    lv_obj_t *conversation_divider;
    lv_obj_t *assistant_text;
    lv_obj_t *footer_divider;
    lv_obj_t *temperature_group;
    lv_obj_t *temperature_title;
    lv_obj_t *temperature_meter;
    lv_obj_t *temperature_hub;
    lv_obj_t *temperature_min;
    lv_obj_t *temperature_max;
    lv_obj_t *temperature_value;
    lv_obj_t *humidity_group;
    lv_obj_t *humidity_title;
    lv_obj_t *humidity_meter;
    lv_obj_t *humidity_hub;
    lv_obj_t *humidity_min;
    lv_obj_t *humidity_max;
    lv_obj_t *humidity_value;
    lv_obj_t *vertical_divider;
    lv_obj_t *light_card;
    lv_obj_t *light_icon;
    lv_obj_t *bulb_halo;
    lv_obj_t *bulb_ray_0;
    lv_obj_t *bulb_ray_1;
    lv_obj_t *bulb_ray_2;
    lv_obj_t *bulb_ray_3;
    lv_obj_t *bulb_ray_4;
    lv_obj_t *bulb_ray_5;
    lv_obj_t *bulb_ray_6;
    lv_obj_t *bulb_ray_7;
    lv_obj_t *bulb_globe;
    lv_obj_t *bulb_base;
    lv_obj_t *bulb_base_line;
    lv_obj_t *light_title;
    lv_obj_t *light_value;
    lv_obj_t *fan_card;
    lv_obj_t *fan_icon;
    lv_obj_t *fan_ring;
    lv_obj_t *fan_blade_0;
    lv_obj_t *fan_blade_1;
    lv_obj_t *fan_blade_2;
    lv_obj_t *fan_hub;
    lv_obj_t *fan_title;
    lv_obj_t *fan_value;
    lv_obj_t *ac_card;
    lv_obj_t *ac_icon;
    lv_obj_t *ac_body;
    lv_obj_t *ac_led;
    lv_obj_t *ac_vent;
    lv_obj_t *ac_air_1;
    lv_obj_t *ac_air_2;
    lv_obj_t *ac_air_3;
    lv_obj_t *ac_title;
    lv_obj_t *ac_power;
    lv_obj_t *ac_temperature;
    lv_obj_t *gallery_title;
    lv_obj_t *gallery_separator;
    lv_obj_t *preview_idle;
    lv_obj_t *preview_title_idle;
    lv_obj_t *preview_animation_idle;
    lv_obj_t *preview_listening;
    lv_obj_t *preview_title_listening;
    lv_obj_t *preview_animation_listening;
    lv_obj_t *preview_thinking;
    lv_obj_t *preview_title_thinking;
    lv_obj_t *preview_animation_thinking;
    lv_obj_t *preview_speaking;
    lv_obj_t *preview_title_speaking;
    lv_obj_t *preview_animation_speaking;
    lv_obj_t *preview_happy;
    lv_obj_t *preview_title_happy;
    lv_obj_t *preview_animation_happy;
    lv_obj_t *preview_confused;
    lv_obj_t *preview_title_confused;
    lv_obj_t *preview_animation_confused;
} objects_t;

extern objects_t objects;

typedef struct {
    lv_meter_scale_t *temperature_scale;
    lv_meter_indicator_t *indicator;
    lv_meter_indicator_t *temperature_arc;
    lv_meter_indicator_t *temperature_needle;
    lv_meter_scale_t *humidity_scale;
    lv_meter_indicator_t *indicator1;
    lv_meter_indicator_t *humidity_arc;
    lv_meter_indicator_t *humidity_needle;
} screen_main_state_t;

extern screen_main_state_t screen_main_state;

void create_screen_main();
void tick_screen_main();

void create_screen_face_expressions();
void tick_screen_face_expressions();

void tick_screen_by_id(enum ScreensEnum screenId);
void tick_screen(int screen_index);

void create_screens();

#ifdef __cplusplus
}
#endif

#endif /*EEZ_LVGL_UI_SCREENS_H*/