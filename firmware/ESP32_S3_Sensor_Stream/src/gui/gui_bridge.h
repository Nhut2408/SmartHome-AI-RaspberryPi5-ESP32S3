#pragma once
#include <Arduino.h>
#include <Adafruit_ST7789.h>
#include <time.h>

#include "runtime/dashboard.h"
typedef DashboardSnapshot GuiSnapshot;
bool guiBegin(Adafruit_ST7789 *display);
void guiPublish(const GuiSnapshot &snapshot);
