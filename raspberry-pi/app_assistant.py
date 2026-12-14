"""Execute bounded absolute device settings from the authenticated app channel.

No cloud AI calls, speech decoding, mode changes or extra network listener here.
"""
import logging
from manual_mode import integer


def prepare_commands(context, data):
    if not isinstance(data, dict) or not data or set(data) - {'fan_level','light_pct','ac_power','ac_temp'}:
        raise ValueError('Unsupported assistant command')
    commands=[]
    if 'fan_level' in data:
        level=integer(data['fan_level'],0,3)
        commands.append(('fan','đặt quạt từ trợ lý app',{'fan':context.fan_level_to_pwm(level)}))
    if 'light_pct' in data:
        percent=integer(data['light_pct'],0,100)
        commands.append(('light','đặt đèn từ trợ lý app',{'light':context.light_pct_to_pwm(percent)}))
    if 'ac_power' in data or 'ac_temp' in data:
        if not {'ac_power','ac_temp'} <= set(data):raise ValueError('AC requires both power and temperature')
        commands.append(('ac','đặt điều hòa từ trợ lý app',{'ac':{'power':integer(data['ac_power'],0,1),'temp':integer(data['ac_temp'],16,30)}}))
    return commands


def execute_assistant(coordinator, data, live=None):
    commands=prepare_commands(coordinator.ctx,data)  # Validate ALL before sending any.
    with coordinator.cmd_exec_lock:
        if live:live()
        if not coordinator.ctx.esp_connected:
            logging.info('[APP ASSISTANT] Hardware offline; no command sent')
            return False
        for device,description,payload in commands:
            if live:live()
            result=coordinator.execute_hardware_command(device,description,payload)
            logging.info('[APP ASSISTANT] device=%s ok=%s req_id=%s',device,result.ok,getattr(result,'req_id',None))
            if not result.ok:return False
    return True
