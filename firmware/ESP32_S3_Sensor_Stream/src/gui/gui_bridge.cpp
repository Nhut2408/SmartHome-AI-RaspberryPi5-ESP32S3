#include "gui_bridge.h"
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/queue.h>
#include <lvgl.h>
#include "generated/ui.h"
#include "runtime/face_anim.h"
#include <math.h>
#include <string.h>

static QueueHandle_t inbox;
static Adafruit_ST7789 *screen;
static lv_color_t pixels[320 * 16];
static lv_disp_draw_buf_t drawBuffer;
static lv_disp_drv_t driver;

static void flush(lv_disp_drv_t *d, const lv_area_t *area, lv_color_t *color) {
  uint32_t count=(area->x2-area->x1+1)*(area->y2-area->y1+1);
  screen->startWrite();
  screen->setAddrWindow(area->x1,area->y1,area->x2-area->x1+1,area->y2-area->y1+1);
  screen->writePixels(reinterpret_cast<uint16_t *>(color),count,true,false);
  screen->endWrite();
  lv_disp_flush_ready(d);
}

static void apply(const GuiSnapshot &s) { dashboard_apply(&s); }

static void task(void *) {
  static_assert(sizeof(lv_color_t) == 2, "RGB565 requires LV_COLOR_DEPTH=16");
  Serial.printf("[TFT TEST] Native %dx%d; LVGL=%u bits; swap=%u\n",
      screen->width(),screen->height(),(unsigned)(sizeof(lv_color_t)*8),LV_COLOR_16_SWAP);
  lv_init();
  lv_disp_draw_buf_init(&drawBuffer,pixels,nullptr,320*16);
  lv_disp_drv_init(&driver);
  driver.hor_res=320;driver.ver_res=240;driver.draw_buf=&drawBuffer;driver.flush_cb=flush;
  if (!lv_disp_drv_register(&driver)) { Serial.println("[GUI] Display registration failed");vTaskDelete(nullptr);return; }
  ui_init();
  face_anim_init(objects.face_animation);
  dashboard_init();
  GuiSnapshot current={};
  snprintf(current.mode,sizeof(current.mode),"MANUAL");
  current.acTemperature=25;
  apply(current);
  Serial.println("[GUI] LCD_SYNC_20261112 READY - LVGL 8.4, Panasonic");
  uint32_t previous=millis(),lastClock=previous-1000;
  for (;;) {
    uint32_t now=millis();lv_tick_inc(now-previous);previous=now;
    if (xQueueReceive(inbox,&current,0)==pdTRUE) apply(current);
    if (now-lastClock>=1000) {
      lastClock=now;
      char timeText[8]="--:--";
      if (current.epoch) {
        time_t epoch=current.epoch+(uint32_t)(now-current.clockBase)/1000+7*3600;
        struct tm local;gmtime_r(&epoch,&local);strftime(timeText,sizeof(timeText),"%H:%M",&local);
      }
      lv_label_set_text(objects.time,timeText);
    }
    dashboard_animate(now);ui_tick();lv_timer_handler();vTaskDelay(pdMS_TO_TICKS(5));
  }
}

bool guiBegin(Adafruit_ST7789 *display) {
  if (inbox || !display) return false;
  inbox=xQueueCreate(1,sizeof(GuiSnapshot));
  if (!inbox) return false;
  screen=display;
  if (xTaskCreatePinnedToCore(task,"TFT_LVGL",12288,nullptr,1,nullptr,0)!=pdPASS) {
    vQueueDelete(inbox);inbox=nullptr;return false;
  }
  return true;
}

void guiPublish(const GuiSnapshot &snapshot) {
  if (inbox) xQueueOverwrite(inbox,&snapshot);
}
