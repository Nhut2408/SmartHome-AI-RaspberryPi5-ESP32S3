#include "dashboard.h"
#include "../generated/ui.h"
#include "../generated/fonts.h"
#include "face_anim.h"
#include <string.h>
#include <math.h>

static DashboardSnapshot current;
static uint32_t previous_frame;
static int fan_angle;
static lv_point_t fan_points[3][5];
static const lv_point_t blade_shape[5]={{12,11},{13,4},{17,5},{18,8},{14,12}};

static void rotate_fan(int angle) {
    lv_obj_t *blades[]={objects.fan_blade_0,objects.fan_blade_1,objects.fan_blade_2};
    for(int b=0;b<3;b++) {
        float r=(angle/10.0f+b*120.0f)*0.01745329252f,cs=cosf(r),sn=sinf(r);
        for(int i=0;i<5;i++) {
            float x=blade_shape[i].x-12,y=blade_shape[i].y-12;
            fan_points[b][i].x=(lv_coord_t)lroundf(12+x*cs-y*sn);
            fan_points[b][i].y=(lv_coord_t)lroundf(12+x*sn+y*cs);
        }
        lv_line_set_points(blades[b],fan_points[b],5);
        lv_obj_invalidate(blades[b]);
    }
}
#define COLOR_DIM 0x506176
#define COLOR_READY 0x34D399
#define COLOR_BUSY 0xFBBF24
#define COLOR_SPEAK 0x38BDF8

DashboardPhase dashboard_phase(const DashboardSnapshot *s) {
    if (!s->linked) return DASH_OFFLINE;
    if (s->speaking) return DASH_SPEAKING;
    if (s->micOpen) return s->commandCapture ? DASH_COMMAND : DASH_WAKE;
    if (!strcmp(s->mode,"MANUAL")) return DASH_MANUAL;
    if (!strcmp(s->stage,"ERROR") || strstr(s->status,"LOA LOI")) return DASH_ERROR;
    if (!strcmp(s->stage,"SPEAKING") || !strcmp(s->stage,"SYNTHESIS")) return DASH_SPEAKING;
    if (!strcmp(s->stage,"TINY") || !strcmp(s->stage,"SMALL") || !strcmp(s->stage,"MEDIUM") ||
        !strcmp(s->stage,"THINKING") || !strcmp(s->stage,"PROCESSING") || !strcmp(s->stage,"LOOKUP") ||
        !strcmp(s->stage,"EXECUTING") || !strcmp(s->stage,"EMOTION")) return DASH_PROCESSING;
    // WAKE/LISTEN from Pi mean intent to open the mic, not evidence that it is open.
    return DASH_OPENING;
}

static void visible(lv_obj_t *obj, bool show) {
    if (show) lv_obj_clear_flag(obj,LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(obj,LV_OBJ_FLAG_HIDDEN);
}

void dashboard_init(void) {
    lv_label_set_text(objects.light_title, "Đèn");
    lv_label_set_text(objects.fan_title, "Quạt");
    lv_obj_set_pos(objects.ac_card,169,205);lv_obj_set_size(objects.ac_card,145,32);
    lv_obj_set_pos(objects.ac_icon,5,4);lv_obj_set_size(objects.ac_icon,42,27);
    lv_obj_set_pos(objects.ac_body,1,0);lv_obj_set_size(objects.ac_body,38,17);
    lv_obj_set_pos(objects.ac_led,32,3);
    static const lv_point_t vent[]={{0,0},{29,0}};
    lv_obj_set_x(objects.ac_vent,5);lv_line_set_points(objects.ac_vent,vent,2);
    lv_obj_set_pos(objects.ac_air_1,9,18);lv_obj_set_pos(objects.ac_air_2,19,18);lv_obj_set_pos(objects.ac_air_3,29,18);
    lv_obj_set_pos(objects.ac_title,52,3);lv_obj_set_size(objects.ac_title,91,12);lv_label_set_text(objects.ac_title,"Máy lạnh");
    lv_obj_set_pos(objects.ac_power,52,16);lv_obj_set_size(objects.ac_power,25,15);
    lv_obj_set_pos(objects.ac_temperature,86,16);lv_obj_set_size(objects.ac_temperature,55,15);
    lv_obj_set_style_text_font(objects.ac_power,&ui_font_ui_11,0);lv_obj_set_style_text_font(objects.ac_temperature,&ui_font_ui_11,0);

    screen_main_state.temperature_arc->type_data.arc.color=lv_color_hex(0xFF514C);
    screen_main_state.humidity_arc->type_data.arc.color=lv_color_hex(0x38BDF8);
    lv_obj_set_style_text_color(objects.temperature_value,lv_color_hex(0xFF514C),0);
    lv_obj_set_style_text_color(objects.humidity_value,lv_color_hex(0x38BDF8),0);
    lv_obj_set_style_bg_color(objects.temperature_hub,lv_color_hex(0xFF514C),0);
    lv_obj_set_style_bg_color(objects.humidity_hub,lv_color_hex(0x38BDF8),0);
    lv_obj_set_size(objects.fan_blade_0,25,25);lv_obj_set_size(objects.fan_blade_1,25,25);lv_obj_set_size(objects.fan_blade_2,25,25);
    previous_frame=0;fan_angle=0;rotate_fan(0);
}

static void gauge(lv_obj_t *obj,lv_meter_indicator_t *arc,lv_meter_indicator_t *needle,float value) {
    int v=(int)lroundf(fmaxf(0,fminf(100,value)));
    lv_meter_set_indicator_end_value(obj,arc,v);lv_meter_set_indicator_value(obj,needle,v);
}

void dashboard_apply(const DashboardSnapshot *s) {
    current=*s;
    DashboardPhase phase=dashboard_phase(s);
    const char *headline="ĐANG MỞ MICRO",*detail="Chờ thông báo CÓ THỂ NÓI";
    face_state_t face=FACE_IDLE;uint32_t color=COLOR_DIM;
    switch(phase) {
    case DASH_OFFLINE:headline="MẤT KẾT NỐI PI";detail="Chưa thể ra lệnh";face=FACE_CONFUSED;color=0xF87171;break;
    case DASH_MANUAL:headline="ĐIỀU KHIỂN QUA APP";detail="Chuyển AI để dùng micro ESP";break;
    case DASH_WAKE:headline="CÓ THỂ NÓI";detail="Gọi 'Ê TRỢ LÝ' + câu lệnh";face=FACE_LISTENING;color=COLOR_READY;break;
    case DASH_COMMAND:headline="NÓI LỆNH NGAY";detail="Không cần gọi trợ lý lại";face=FACE_LISTENING;color=COLOR_READY;break;
    case DASH_PROCESSING:headline="ĐANG XỬ LÝ - XIN CHỜ";detail=!strcmp(s->stage,"LOOKUP")?"Đang tra cứu thông tin":"Micro đã đóng, chưa nói tiếp";face=FACE_THINKING;color=COLOR_BUSY;break;
    case DASH_SPEAKING:headline="AI ĐANG TRẢ LỜI";detail="Chờ đến khi micro mở lại";face=FACE_SPEAKING;color=COLOR_SPEAK;break;
    case DASH_ERROR:headline="CHƯA XỬ LÝ ĐƯỢC";detail="Chờ micro mở để thử lại";face=FACE_CONFUSED;color=0xF87171;break;
    default:break;
    }
    lv_label_set_text(objects.user_text,headline);lv_label_set_text(objects.assistant_text,detail);
    lv_obj_set_style_text_color(objects.user_text,lv_color_hex(color),0);
    lv_obj_set_style_bg_color(objects.wake_dot,lv_color_hex(color),0);
    lv_label_set_text_fmt(objects.connection,"%s | %s",s->mode,s->linked?"PI ONLINE":"NO PI");
    lv_obj_set_style_text_color(objects.connection,lv_color_hex(s->linked?COLOR_READY:0xF87171),0);
    face_anim_set_state(face);

    lv_label_set_text_fmt(objects.light_value,"%u%%",s->light*100U/255);
    unsigned fan_level=s->fan==0?0:s->fan<=95?1:s->fan<=185?2:3;
    if(fan_level) lv_label_set_text_fmt(objects.fan_value,"Mức %u",fan_level);
    else lv_label_set_text(objects.fan_value,"Tắt");
    lv_label_set_text(objects.ac_power,s->acOn?"Bật":"Tắt");
    if(s->acOn) {
        lv_label_set_text_fmt(objects.ac_temperature,"%u°C",s->acTemperature);
        lv_obj_clear_flag(objects.ac_temperature,LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_label_set_text(objects.ac_temperature,"");
        lv_obj_add_flag(objects.ac_temperature,LV_OBJ_FLAG_HIDDEN);
    }
    lv_obj_set_style_bg_color(objects.bulb_globe,lv_color_hex(s->light?0xFFE07B:COLOR_DIM),0);
    lv_obj_set_style_border_color(objects.light_card,lv_color_hex(s->light?0xFBBF24:COLOR_DIM),0);
    lv_obj_t *rays[]={objects.bulb_halo,objects.bulb_ray_0,objects.bulb_ray_1,objects.bulb_ray_2,objects.bulb_ray_3,objects.bulb_ray_4,objects.bulb_ray_5,objects.bulb_ray_6,objects.bulb_ray_7};
    for(unsigned i=0;i<sizeof(rays)/sizeof(rays[0]);i++)visible(rays[i],s->light>0);
    lv_obj_set_style_opa(objects.fan_icon,s->fan?LV_OPA_COVER:110,0);
    lv_obj_set_style_border_color(objects.fan_card,lv_color_hex(s->fan?0x34D399:COLOR_DIM),0);
    lv_obj_set_style_bg_color(objects.ac_led,lv_color_hex(s->acOn?0x34D399:COLOR_DIM),0);
    lv_obj_set_style_border_color(objects.ac_card,lv_color_hex(s->acOn?COLOR_SPEAK:COLOR_DIM),0);
    lv_obj_set_style_line_width(objects.ac_vent,s->acOn?3:1,0);lv_obj_set_y(objects.ac_vent,s->acOn?14:12);
    visible(objects.ac_air_1,s->acOn);visible(objects.ac_air_2,s->acOn);visible(objects.ac_air_3,s->acOn);

    if(s->sensorValid && isfinite(s->temperature) && isfinite(s->humidity)) {
        lv_label_set_text_fmt(objects.temperature_value,"%.1f°C",s->temperature);lv_label_set_text_fmt(objects.humidity_value,"%.0f%%",s->humidity);
        gauge(objects.temperature_meter,screen_main_state.temperature_arc,screen_main_state.temperature_needle,s->temperature);
        gauge(objects.humidity_meter,screen_main_state.humidity_arc,screen_main_state.humidity_needle,s->humidity);
    } else {lv_label_set_text(objects.temperature_value,"--°C");lv_label_set_text(objects.humidity_value,"--%");}
}

void dashboard_animate(uint32_t now) {
    if((uint32_t)(now-previous_frame)<80)return;
    uint32_t elapsed=now-previous_frame;previous_frame=now;
    if(current.fan) {
        fan_angle=(fan_angle+(int)(elapsed*(10+current.fan/16)/10))%3600;
        rotate_fan(fan_angle);
    }
    if(current.acOn) {
        lv_opa_t opa=(lv_opa_t)(130+(now/80%5)*25);
        lv_obj_set_style_opa(objects.ac_air_1,opa,0);lv_obj_set_style_opa(objects.ac_air_2,opa,0);lv_obj_set_style_opa(objects.ac_air_3,opa,0);
    }
}
