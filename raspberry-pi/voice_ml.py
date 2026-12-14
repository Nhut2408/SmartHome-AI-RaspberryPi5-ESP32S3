"""Small JSON-exported text classifier; no sklearn dependency in the server."""
from collections import Counter
import json
import logging
import math
from pathlib import Path
import re
import unicodedata

COMMANDS = {'music_on':'bật nhạc', 'music_off':'tắt nhạc', 'light_on':'bật đèn',
            'light_off':'tắt đèn', 'fan_on':'bật quạt', 'fan_off':'tắt quạt',
            'ac_on':'bật máy lạnh', 'ac_off':'tắt máy lạnh'}
DEVICES = {'music':r'\bnhạc\b', 'light':r'\bđèn\b', 'fan':r'\bquạt\b',
           'ac':r'\b(?:máy lạnh|điều hòa)\b'}
BLOCK = re.compile(r'\b(?:đừng|không|chưa|hủy|nếu|khi|sau|trước|hay|hoặc|và|nhưng|rồi|giải thích|tại sao|vì sao|thế nào|bao nhiêu|làm sao|có|muốn|cách|biết|hướng dẫn|nhắc|nói|bảo|yêu cầu|ví dụ|kể|đang)\b')


def normalize(text):
    return ' '.join(re.sub(r'[^\w\s]', ' ', unicodedata.normalize('NFC', text).casefold()).split())


def blocked(text):
    return '?' in text or bool(re.search(r'\d', text)) or bool(BLOCK.search(normalize(text)))


def conflicts(text, intent):
    body = normalize(text)
    if blocked(text):
        return True
    if intent not in COMMANDS:
        return False
    device, action = intent.split('_')
    if any(name != device and re.search(pattern, body) for name,pattern in DEVICES.items()):
        return True
    on = bool(re.search(r'\b(?:bật|mở)\b', body))
    off = bool(re.search(r'\b(?:tắt|dừng|ngừng)\b', body))
    return (on and off) or (action == 'on' and off) or (action == 'off' and on)


class TextModel:
    def __init__(self, data):
        self.data = data
        self.vocab = data['vocabulary']

    def vector(self, text):
        text = normalize(text)
        counts = Counter(text[i:i+n] for n in range(2,6) for i in range(len(text)-n+1))
        values = {self.vocab[term]:(1+math.log(count))*self.data['idf'][self.vocab[term]]
                  for term,count in counts.items() if term in self.vocab}
        length = math.sqrt(sum(v*v for v in values.values()))
        return {index:value/length for index,value in values.items()} if length else {}

    def predict(self, text):
        values = self.vector(text)
        if not values:
            return dict(intent='unknown', score=0., margin=0., similarity=0.)
        logits = [bias+sum(weights[i]*v for i,v in values.items())
                  for bias,weights in zip(self.data['intercept'],self.data['coefficients'])]
        scores = [math.exp(x-max(logits)) for x in logits]
        total = sum(scores)
        scores = [s/total for s in scores]
        order = sorted(range(len(scores)),key=lambda i:scores[i],reverse=True)
        intent = self.data['classes'][order[0]]
        refs = self.data['references'].get(intent, [])
        similarity = max((sum(values.get(int(i),0.)*v for i,v in ref.items()) for ref in refs),default=0.)
        return dict(intent=intent, score=scores[order[0]], margin=scores[order[0]]-scores[order[1]], similarity=similarity)

    def decide(self, text, has_wake):
        result = self.predict(text)
        policy = self.data['policy']
        intent = result['intent']
        result['command'] = None
        result['reason'] = 'uncertain'
        if not has_wake:
            result['reason'] = 'no_wake'
        elif conflicts(text,intent):
            result['reason'] = 'negation_question_or_conflict'
        elif (intent in policy['enabled_commands'] and result['score'] >= policy['score']
              and result['margin'] >= policy['margin'] and result['similarity'] >= policy['similarity']):
            result['command'] = COMMANDS[intent]
            result['reason'] = 'accepted'
        return result


class VoiceML:
    def __init__(self, path=None):
        self.models = {}
        path = Path(path) if path else Path(__file__).with_name('voice_ml_models.json')
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if data.get('schema') != 1:
                raise ValueError('Unsupported model schema')
            self.models = {name:TextModel(model) for name,model in data['models'].items()}
            logging.info('[VOICE ML] Loaded text classifiers: %s', ', '.join(self.models))
        except (OSError, ValueError, KeyError, TypeError):
            logging.warning('[VOICE ML] No usable classifier; keep existing Medium route', exc_info=True)

    def decide(self, text, model='tiny', has_wake=False):
        try:
            return self.models[model].decide(text,has_wake)
        except (KeyError, TypeError, ValueError, IndexError, OverflowError):
            return dict(command=None, reason='model_unavailable')


_MODEL = None

def classify_fast(text, model='tiny', has_wake=False):
    global _MODEL
    if _MODEL is None:
        _MODEL = VoiceML()
    return _MODEL.decide(text,model,has_wake)
