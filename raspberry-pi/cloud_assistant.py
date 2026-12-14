"""Text-only app assistant. Separate bounded worker; ESP voice pipeline stays intact."""
import base64
from collections import OrderedDict
from datetime import datetime
import json
import logging
import math
import os
from pathlib import Path
import queue
import re
import threading
import time
import unicodedata
from zoneinfo import ZoneInfo
import urllib.error
import urllib.request



def normalize(text):
    return re.sub(r'\s+', ' ', re.sub(r'[.,!;:]', ' ', unicodedata.normalize('NFC', text).lower())).strip()


def direct(text):
    """Full utterance match only; questions, negation, unknown objects fall through."""
    text = normalize(text)
    match = re.fullmatch(r'(bật|mở|tắt|dừng|ngừng) (đèn|quạt|máy lạnh|điều hòa)(?: (?:đi|giúp tôi|cho tôi))?', text)
    if match:
        verb, name = match.groups()
        return [{'id': {'đèn':'light','quạt':'fan','máy lạnh':'ac','điều hòa':'ac'}[name], 'on':verb in ('bật','mở')}]
    match = re.fullmatch(r'(?:bật|đặt|chỉnh|mở) đèn (?:ở mức |mức )?(\d{1,3})(?:%| phần trăm)(?: đi| giúp tôi)?', text)
    if match and 0 <= int(match[1]) <= 100:
        return [{'id':'light','on':int(match[1]) > 0,'brightness':int(match[1])}]
    match = re.fullmatch(r'(?:bật|đặt|chỉnh|mở) quạt (?:ở )?(?:mức|số) ([1-3])(?: đi| giúp tôi)?', text)
    if match:return [{'id':'fan','on':True,'level':int(match[1])}]
    match = re.fullmatch(r'(?:bật|đặt|chỉnh|mở) (?:máy lạnh|điều hòa) (\d{2}) độ(?: c)?(?: đi| giúp tôi)?', text)
    if match and 16 <= int(match[1]) <= 30:return [{'id':'ac','on':True,'target':int(match[1])}]
    return None


def validate_commands(items):
    if not isinstance(items,list) or not 1 <= len(items) <= 3:raise ValueError('Lệnh thiết bị chưa hợp lệ.')
    result=[]; seen=set()
    for item in items:
        if not isinstance(item,dict):raise ValueError('Lệnh chưa hợp lệ.')
        name=item.get('id'); on=item.get('on')
        if name not in ('light','fan','ac') or name in seen or type(on) is not bool:raise ValueError('Thiết bị chưa hợp lệ.')
        field,low,high={'light':('brightness',0,100),'fan':('level',1,3),'ac':('target',16,30)}[name]
        if set(item)-{'id','on',field}:raise ValueError('Thuộc tính chưa được hỗ trợ.')
        copy={'id':name,'on':on}; seen.add(name)
        if field in item:
            value=item[field]
            if type(value) is not int or not low <= value <= high:raise ValueError('Thông số ngoài phạm vi.')
            copy[field]=value
        result.append(copy)
    return result


from pi_qwen import PiQwen


class AppAssistant:
    def __init__(self,coord,publish,reasoner=None):
        self.coord=coord;self.publish=publish;self.reasoner=reasoner or PiQwen(getattr(coord,'config',None))
        self.queue=queue.Queue(8);self.stop=threading.Event();self.lock=threading.RLock()
        self.seen=OrderedDict();self.sessions=OrderedDict();self.cancelled=set()

    def start(self):threading.Thread(target=self.worker,name='app-pi-qwen',daemon=True).start()

    def receive(self,msg):
        if msg.retain or len(msg.payload)>8192:return
        parts=msg.topic.split('/')
        if len(parts)<3 or parts[-1] not in ('request','cancel') or not re.fullmatch(r'[a-f0-9]{32}',parts[-2]):return
        session=parts[-2]
        try:
            data=json.loads(msg.payload);rid=data['id'];stamp=data['ts']/1000
            if not re.fullmatch(r'[a-f0-9]{16}',rid) or not math.isfinite(stamp) or not -10<=time.time()-stamp<=30:raise ValueError()
            key=(session,rid)
            with self.lock:
                if parts[-1]=='cancel':
                    if key in self.seen and self.seen[key] is None:self.cancelled.add(key)
                    return
                text=data.get('text','');action=data.get('action','ask')
                if not isinstance(text,str) or len(text)>1000 or action not in ('ask','confirm','photo','reset'):raise ValueError()
                if 'audio' in data:raise ValueError()  # Audio never crosses the broker.
                if key in self.seen:
                    if self.seen[key] is not None:self.reply(session,rid,self.seen[key])
                    return
                while len(self.seen)>=64:
                    done=next((k for k,v in self.seen.items() if v is not None),None)
                    if done is None:raise ValueError()
                    del self.seen[done]
                self.seen[key]=None
            try:self.queue.put_nowait((session,rid,text.strip(),action,stamp+55))
            except queue.Full:self.complete(session,rid,{'ok':False,'error':'Pi đang bận. Hãy thử lại sau.'})
        except (ValueError,TypeError,KeyError):logging.warning('[APP PI] Rejected malformed/expired request')

    def reply(self,session,rid,result):self.publish('assistant/'+session+'/result',dict(result,id=rid,timestamp=time.time()),retain=False)

    def complete(self,session,rid,result):
        # Never retain private images in the deduplication cache.
        with self.lock:
            self.seen[(session,rid)]=dict(result,image=None) if result.get('image') else result
            self.cancelled.discard((session,rid))
        self.reply(session,rid,result)

    def live(self,session,rid,deadline):
        if self.stop.is_set() or time.time()>=deadline or (session,rid) in self.cancelled:raise ValueError('Đã hủy hoặc yêu cầu hết hạn. Hãy kiểm tra trạng thái trước khi thử lại.')

    def state(self):
        c=self.coord;ctx=c.ctx
        with ctx.lock:
            fresh=ctx.esp_connected and time.monotonic()-getattr(ctx,'last_esp_rx_monotonic',0)<15
            return {'hardwareOnline':fresh,'temperature':ctx.temp if fresh and ctx.has_real_sensor else None,
                'humidity':ctx.hum if fresh and ctx.has_real_sensor else None,'fan':ctx.pwm_to_fan_level() if fresh else None,
                'light':round(ctx.light*100/255) if fresh else None,'acPower':bool(ctx.ac_power) if fresh else None,
                'acTarget':ctx.ac_temp if fresh else None,'radar':getattr(ctx,'radar_detected',None) if fresh else None,'mode':c.get_mode()}

    def fields(self,commands):
        ctx=self.coord.ctx;data={}
        for item in validate_commands(commands):
            name=item['id'];on=item['on']
            if name=='light':data['light_pct']=item.get('brightness',round((ctx.light or ctx.prev_light or 255)*100/255)) if on else 0
            elif name=='fan':data['fan_level']=item.get('level',ctx.pwm_to_fan_level() or 2) if on else 0
            else:data.update(ac_power=int(on),ac_temp=item.get('target',ctx.ac_temp))
        return data

    def execute(self,commands,session,rid,deadline):
        from app_assistant import execute_assistant
        data=self.fields(commands);self.live(session,rid,deadline)
        ok=execute_assistant(self.coord,data,live=lambda:self.live(session,rid,deadline))
        if not ok:raise ValueError('ESP chưa xác nhận hoàn tất. Có thể một phần lệnh đã chạy; hãy kiểm tra trạng thái.')
        descriptions=[]
        if 'light_pct' in data:descriptions.append('đã tắt đèn' if data['light_pct']==0 else 'đã bật đèn '+str(data['light_pct'])+'%')
        if 'fan_level' in data:descriptions.append('đã tắt quạt' if data['fan_level']==0 else 'đã bật quạt mức '+str(data['fan_level']))
        if 'ac_power' in data:descriptions.append('đã gửi lệnh tắt điều hòa' if not data['ac_power'] else 'đã gửi lệnh bật điều hòa '+str(data['ac_temp'])+'°C')
        return {'ok':True,'kind':'executed','reply':('; '.join(descriptions)+'.').capitalize(),'state':self.state()}

    def photo(self,session,rid,deadline):
        self.live(session,rid,deadline)
        if not self.state()['hardwareOnline']:raise ValueError('Camera/ESP ngoại tuyến. Chưa chụp ảnh.')
        path=self.coord.request_single_camera_snap(timeout=5)
        self.live(session,rid,deadline)
        if not path:raise ValueError('Camera chưa trả ảnh. Hãy thử lại sau.')
        import cv2
        frame=cv2.imread(str(path))
        if frame is None:raise ValueError('Ảnh camera bị lỗi, không hiển thị ảnh cũ.')
        h,w=frame.shape[:2]
        if w>1024:frame=cv2.resize(frame,(1024,max(1,round(h*1024/w))),interpolation=cv2.INTER_AREA)
        raw=None
        for quality in (88,78,65,50):
            success,encoded=cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,quality])
            if success and len(encoded)<=180*1024:raw=encoded.tobytes();break
        if raw is None:raise ValueError('Ảnh quá lớn. Chưa gửi ảnh qua MQTT.')
        self.live(session,rid,deadline)
        return {'ok':True,'kind':'photo','reply':'Ảnh vừa chụp từ camera ESP.','image':{'mime':'image/jpeg','data':base64.b64encode(raw).decode(),'capturedAt':datetime.now().astimezone().isoformat(),'width':frame.shape[1],'height':frame.shape[0]}}

    def process(self,session,rid,text,action,deadline):
        self.live(session,rid,deadline)
        now=time.time()
        with self.lock:
            for name in list(self.sessions):
                if now-self.sessions[name]['at']>1800:del self.sessions[name]
            if session not in self.sessions:
                if len(self.sessions)>=32:self.sessions.popitem(last=False)
                self.sessions[session]={'history':[],'pending':None,'at':now}
            memory=self.sessions[session];memory['at']=now;self.sessions.move_to_end(session)
        if action=='reset':memory.update(history=[],pending=None);return {'ok':True,'kind':'answer','reply':'Đã bắt đầu phiên mới.'}
        if action=='confirm':
            pending=memory['pending'];memory['pending']=None
            if not pending or pending['expires']<now:raise ValueError('Đề xuất đã hết hạn. Hãy nói lại yêu cầu.')
            return self.execute(pending['commands'],session,rid,deadline)
        if action=='photo':return self.photo(session,rid,deadline)
        if not text:raise ValueError('Chưa có nội dung yêu cầu.')
        state=self.state();plain=normalize(text)
        if plain in ('đồng ý','được','vâng','ok','thực hiện','làm đi') and memory['pending']:
            pending=memory['pending'];memory['pending']=None
            if pending['expires']<now:raise ValueError('Đề xuất đã hết hạn. Hãy nói lại yêu cầu.')
            return self.execute(pending['commands'],session,rid,deadline)
        if re.fullmatch(r'(?:hãy |giúp tôi )?chụp(?: ảnh| hình)?(?: camera| căn phòng| phòng)?(?: cho tôi| giúp tôi)?(?: đi)?',plain):return self.photo(session,rid,deadline)
        commands=direct(text)
        if commands:decision={'kind':'execute','commands':commands,'reply':''}
        elif re.search(r'(?:đọc sách|đọc truyện)',plain):decision={'kind':'proposal','commands':[{'id':'light','on':True,'brightness':100}],'reply':'Bạn muốn bật đèn 100% để đọc sách không?'}
        elif plain in ('tôi muốn đi ngủ','tôi đi ngủ','tôi muốn ngủ'):decision={'kind':'clarify','commands':[],'reply':'Bạn muốn tắt đèn hay để đèn ngủ bao nhiêu phần trăm?'}
        elif re.fullmatch(r'(?:bây giờ |hiện tại )?(?:là )?mấy giờ\??',plain):decision={'kind':'answer','commands':[],'reply':datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('Bây giờ là %H giờ %M phút.')}
        elif re.fullmatch(r'hôm nay (?:là )?ngày (?:mấy|bao nhiêu)\??',plain):decision={'kind':'answer','commands':[],'reply':datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('Hôm nay là ngày %d tháng %m năm %Y.')}
        elif re.search(r'(?:có ai|có người|ai trong phòng)',plain):
            reply='Cảm biến đang ngoại tuyến, tôi chưa biết có người hay không.' if not state['hardwareOnline'] else ('RD-04 đang phát hiện có người trong vùng cảm biến; chưa biết danh tính hoặc số người.' if state['radar'] else 'RD-04 chưa phát hiện có người trong vùng cảm biến; không đủ để kết luận cả phòng trống.')
            decision={'kind':'answer','commands':[],'reply':reply}
        else:decision=self.reasoner.ask(text,state,memory['history'][-12:],memory['pending'],deadline)
        self.live(session,rid,deadline)
        if not isinstance(decision,dict) or decision.get('kind') not in ('execute','proposal','answer','clarify','capture'):raise ValueError('Quyết định AI chưa hợp lệ.')
        kind=decision['kind'];reply=decision.get('reply','');commands=decision.get('commands',[])
        if not isinstance(reply,str) or len(reply)>2000:raise ValueError('Câu trả lời chưa hợp lệ.')
        if kind in ('execute','proposal','capture') and re.search(r'\b(?:đừng|không|hủy|huỷ|thôi)\b',plain):
            kind='answer';commands=[];reply='Tôi giữ nguyên thiết bị.'
        if kind=='capture':
            if commands:raise ValueError('Lệnh chụp ảnh không hợp lệ.')
            if not re.search(r'\bchụp\b',plain) or re.search(r'\b(?:đã|chưa|vì sao|tại sao)\b',plain):raise ValueError('Chưa có yêu cầu chụp ảnh rõ ràng.')
            return self.photo(session,rid,deadline)
        if kind in ('execute','proposal'):
            commands=validate_commands(commands)
            if kind=='execute' and (not re.search(r'\b(?:bật|tắt|mở|đóng|chỉnh|đặt|tăng|giảm|hạ|dừng|ngừng)\b',plain) or '?' in text or re.search(r'\b(?:nên|vì sao|tại sao|đã bật|đã tắt|đang bật|chưa bật|chưa tắt|bao nhiêu|thế nào)\b',plain)):kind='proposal'
            if kind=='execute':memory['pending']=None;result=self.execute(commands,session,rid,deadline);reply=result['reply']
            else:
                memory['pending']={'commands':commands,'expires':now+90};result={'ok':True,'kind':'proposal','commands':commands,'expires':(now+90)*1000}
                names=[]
                for c in commands:names.append(('Bật ' if c['on'] else 'Tắt ')+{'light':'đèn','fan':'quạt','ac':'điều hòa'}[c['id']]+(' '+str(c['brightness'])+'%' if 'brightness' in c else ' mức '+str(c['level']) if 'level' in c else ' '+str(c['target'])+'°C' if 'target' in c else ''))
                reply='; '.join(names)+'. Bạn muốn thực hiện không?'
        else:
            if commands:raise ValueError('Câu trả lời và lệnh mâu thuẫn.')
            if re.search(r'đã\s+(bật|tắt|chỉnh|đặt|tăng|giảm)',reply,re.I):reply='Tôi chưa gửi lệnh trong lượt này. Bạn muốn thay đổi thiết bị nào?'
            result={'ok':True,'kind':kind}
            if re.search(r'\b(?:không|hủy|huỷ|thôi|đừng)\b',plain):memory['pending']=None
        result['reply']=reply
        memory['history'].extend([{'role':'user','text':text},{'role':'assistant','text':reply}]);memory['history']=memory['history'][-12:]
        logging.info('[APP TEXT] %s',json.dumps({'id':rid,'text':text,'kind':result['kind'],'reply':reply},ensure_ascii=False))
        return result

    def worker(self):
        while not self.stop.is_set():
            try:job=self.queue.get(timeout=.5)
            except queue.Empty:continue
            session,rid,text,action,deadline=job
            try:result=self.process(*job)
            except ValueError as error:result={'ok':False,'error':str(error)}
            except Exception:
                logging.exception('[APP PI] Request failed')
                result={'ok':False,'error':'Pi chưa xử lý được yêu cầu. Chưa xác nhận lệnh.'}
            self.complete(session,rid,result);self.queue.task_done()
