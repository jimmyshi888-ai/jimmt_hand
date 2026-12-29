import math

MIN_DETECTION_CONFIDENCE = 0.75
MIN_TRACKING_CONFIDENCE = 0.75

# 幾何門檻（組員四整合時校正，依據見 docs/門檻校正紀錄.md；括號內為組員一初始值）
FINGER_PIP_MIN = 140     # 四指伸直：PIP 角度下限（160）
FINGER_DIP_MIN = 120     # 四指伸直：DIP 角度下限（150）
FINGER_FOLD_MAX = 130    # 四指屈曲：PIP 角度上限（145）
THUMB_IP_MIN = 150       # 拇指伸直：IP 角度下限（150，未變）
THUMB_SPREAD_MIN = 0.45  # 拇指伸直：指尖到食指根部 / 手掌尺度（0.55）

def distance(a, b):
    return math.dist(a, b)

def angle(a, b, c):
    u = [x-y for x,y in zip(a,b)]
    v = [x-y for x,y in zip(c,b)]
    d = math.sqrt(sum(x*x for x in u)*sum(x*x for x in v))
    if d < 1e-9:
        return 0.0
    return math.degrees(math.acos(max(-1,min(1,sum(x*y for x,y in zip(u,v))/d))))

def classify(landmarks):
    if landmarks is None:
        return 'No_Hand', []
    p = [(q.x,q.y,q.z) for q in landmarks]
    if len(p)!=21 or not all(math.isfinite(v) for q in p for v in q):
        return 'Unknown', []
    scale = distance(p[0],p[9])
    if scale < 1e-6:
        return 'Unknown', []
    center = tuple((p[0][i]+p[9][i])/2 for i in range(3))
    extended = [angle(p[2],p[3],p[4]) >= THUMB_IP_MIN and distance(p[4],p[5]) > THUMB_SPREAD_MIN*scale]
    folded = [distance(p[4],center) < .85*scale and not extended[0]]
    for m in (5,9,13,17):
        a = angle(p[m],p[m+1],p[m+2])
        b = angle(p[m+1],p[m+2],p[m+3])
        extended.append(a>=FINGER_PIP_MIN and b>=FINGER_DIP_MIN and distance(p[m+3],p[0])>distance(p[m+1],p[0]))
        folded.append(a<FINGER_FOLD_MAX and distance(p[m+3],center)<.9*scale)
    if all(folded): return 'Closed_Fist', extended
    if all(extended): return 'Open_Palm', extended
    # 拇指只要求「沒有伸直」：指向時拇指常貼在中指側邊，不一定收進掌心。
    if extended[1] and not extended[0] and all(folded[2:]): return 'Pointing_Up', extended
    return 'Unknown', extended

class SafetyGate:
    def __init__(self, frames=3):
        self.frames = frames
        self.previous = None
        self.count = 0
    def update(self, gesture):
        if gesture not in ('Open_Palm','Pointing_Up'):
            self.previous, self.count = None, 0
            return 'LOCKED'
        self.count = self.count+1 if gesture == self.previous else 1
        self.previous = gesture
        if self.count < self.frames: return 'LOCKED'
        return 'SWIPE' if gesture == 'Open_Palm' else 'POINTER'
