#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <time.h>
#include <lvgl.h>
typedef struct {
    float temperature, humidity;
    bool sensorValid, linked, acOn;
    uint8_t light, fan, acTemperature;
    time_t epoch;
    uint32_t clockBase;
    char mode[12], stage[24], status[128];
    bool micOpen, speaking, commandCapture, person, radarReady;
} DashboardSnapshot;
#ifdef __cplusplus
extern "C" {
#endif
typedef enum { DASH_OFFLINE, DASH_MANUAL, DASH_OPENING, DASH_WAKE,
    DASH_COMMAND, DASH_PROCESSING, DASH_SPEAKING, DASH_ERROR } DashboardPhase;
DashboardPhase dashboard_phase(const DashboardSnapshot *s);
void dashboard_init(void);
void dashboard_apply(const DashboardSnapshot *s);
void dashboard_animate(uint32_t now);
#ifdef __cplusplus
}
#endif
