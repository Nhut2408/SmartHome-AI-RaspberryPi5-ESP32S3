"""Independent low-latency MQTT transport. ThingSpeak remains telemetry storage."""
from collections import OrderedDict
import json
import logging
import math
from pathlib import Path
import queue
import re
import ssl
import threading
import time
import uuid
from cloud_assistant import AppAssistant

def load_config(path=None):
    path=Path(path or Path.home()/'smart_home_ai/private_mqtt.json')
    if not path.exists():return None
    cfg=json.loads(path.read_text())
    if not cfg.get('enabled'):return None
    if not re.fullmatch(r'[A-Za-z0-9.-]+',cfg['host']):raise ValueError('Invalid broker host')
    if not re.fullmatch(r'[A-Za-z0-9_/-]+',cfg['namespace']):raise ValueError('Invalid namespace')
    if not cfg.get('username') or not cfg.get('password'):raise ValueError('Missing broker credentials')
    return cfg

class PrivateMqtt:
    def __init__(self,coord,cfg,client=None):
        self.coord=coord;self.cfg=cfg;self.prefix=cfg['namespace'].rstrip('/');self.connected=False
        self.stop_event=threading.Event();self.lock=threading.RLock();self.seen=OrderedDict();self.last_snapshot=None;self.last_publish=0.0
        if client is None:
            import paho.mqtt.client as mqtt
            client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='sh-pi-'+uuid.uuid4().hex[:16])
        self.client=client
        self.assistant=AppAssistant(coord,self.publish)
        client.username_pw_set(cfg['username'],cfg['password'])
        client.tls_set_context(ssl.create_default_context())
        client.reconnect_delay_set(1,15)
        client.will_set(self.prefix+'/availability',json.dumps({'online':False}),qos=1,retain=True)
        client.on_connect=self.on_connect;client.on_disconnect=self.on_disconnect;client.on_message=self.on_message
    def start(self):
        self.assistant.start()
        self.client.connect_async(self.cfg['host'],self.cfg.get('port',8883),keepalive=30)
        self.client.loop_start()
        threading.Thread(target=self.worker,daemon=True,name='private-mqtt-state').start()
    def on_connect(self,client,userdata,flags,reason,*args):
        self.connected=(reason==0)
        if self.connected:
            client.subscribe(self.prefix+'/command',qos=1)
            client.subscribe(self.prefix+'/assistant/+/request',qos=1)
            client.subscribe(self.prefix+'/assistant/+/cancel',qos=1)
            self.publish('availability',{'online':True},retain=True)
            self.publish_state()
        logging.info('[PRIVATE MQTT] connected=%s',self.connected)
    def on_disconnect(self,*args):self.connected=False
    def publish(self,suffix,data,retain=False):
        if self.connected:self.client.publish(self.prefix+'/'+suffix,json.dumps(data,ensure_ascii=False),qos=1,retain=retain)
    def snapshot(self):
        c=self.coord;ctx=c.ctx
        with ctx.lock:
            return {'field1':ctx.temp if ctx.has_real_sensor else None,'field2':ctx.hum if ctx.has_real_sensor else None,
                'field3':ctx.pwm_to_fan_level(),'field4':round(ctx.light*100/255),'field5':int(ctx.ac_power),
                'field6':ctx.ac_temp,'field7':int(c.get_mode()=='ai'),
                'status':'SRC_PI5|hw:'+('ONLINE' if ctx.esp_connected else 'OFFLINE')+'|caps:assistant_v1|app:cloud_v2|app:qwen_v1',
                'created_at':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}
    def publish_state(self):
        data=self.snapshot();self.last_snapshot={k:v for k,v in data.items() if k!='created_at'}
        self.last_publish=time.monotonic();self.publish('state',data,retain=True)
    def finish(self,command_id,ok):
        with self.lock:
            entry=self.seen.get(command_id)
            if entry is None:return
            entry['result']=bool(ok);entry['completed']=True
        self.publish_state()
        self.publish('ack',{'id':command_id,'ok':bool(ok),'timestamp':time.time(),'packet':self.snapshot()})
    def on_message(self,client,userdata,msg):
        if msg.topic.startswith(self.prefix+'/assistant/'):
            self.assistant.receive(msg);return
        if msg.topic!=self.prefix+'/command' or msg.retain:return
        command_id=None
        try:
            if len(msg.payload)>4096:raise ValueError('Payload too large')
            data=json.loads(msg.payload);command_id=data['id']
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,24}',command_id):raise ValueError('Bad id')
            stamp=float(data['ts'])/1000;age=time.time()-stamp
            if not math.isfinite(age) or not -10<=age<=30:raise ValueError('Expired')
            target=data['target'];fields=data['fields']
            if target not in ('fan','light','ac','mode','scenario','assistant') or not isinstance(fields,dict):raise ValueError('Bad target')
            allowed={'field1':'fan_level','field2':'light_pct','field4':'ac_power','field6':'ac_temp','field7':'auto_mode'}
            if not fields or set(fields)-set(allowed):raise ValueError('Bad fields')
            bounds={'field1':(0,3),'field2':(0,100),'field4':(0,1),'field6':(16,30),'field7':(0,1)}
            for k,v in fields.items():
                n=float(v);lo,hi=bounds[k]
                if not math.isfinite(n) or not n.is_integer() or not lo<=n<=hi:raise ValueError('Bad value')
            expected={'fan':{'field1'},'light':{'field2'},'ac':{'field4','field6'},'mode':{'field7'}}
            if target in expected and set(fields)!=expected[target]:raise ValueError('Fields do not match target')
            if target in ('scenario','assistant') and ('field7' in fields or (('field4' in fields)!=('field6' in fields))):raise ValueError('Bad scenario')
            with self.lock:
                if command_id in self.seen:
                    entry=self.seen[command_id]
                    if entry['completed']:self.finish(command_id,entry['result'])
                    return
                # Never evict an in-flight command, and never auto-replay after reconnect.
                while len(self.seen)>=1024:
                    key=next((k for k,v in self.seen.items() if v['completed']),None)
                    if key is None:raise ValueError('Busy')
                    del self.seen[key]
                self.seen[command_id]={'completed':False,'result':False}
            try:self.coord.app_cmd_queue.put_nowait({'target':target,'data':{allowed[k]:v for k,v in fields.items()},'id':command_id,'expires_at':stamp+30})
            except queue.Full:self.finish(command_id,False)
        except (ValueError,TypeError,KeyError,OverflowError,AttributeError):
            if isinstance(command_id,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,24}',command_id):
                self.publish('ack',{'id':command_id,'ok':False,'timestamp':time.time(),'error':'invalid_or_expired'})
            logging.warning('[PRIVATE MQTT] Rejected command')
    def worker(self):
        while not self.stop_event.wait(1):
            if self.connected:
                data={k:v for k,v in self.snapshot().items() if k!='created_at'}
                if data!=self.last_snapshot or time.monotonic()-self.last_publish>=15:self.publish_state()
    def close(self):
        self.assistant.stop.set()
        self.stop_event.set();self.publish('availability',{'online':False},retain=True)
        self.client.disconnect();self.client.loop_stop();self.connected=False
