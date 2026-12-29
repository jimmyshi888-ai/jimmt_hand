import cv2
import mediapipe as mp
from src.finger_utils import classify, SafetyGate, MIN_DETECTION_CONFIDENCE, MIN_TRACKING_CONFIDENCE

def main():
    cap = cv2.VideoCapture(0)
    gate = SafetyGate()
    try:
        with mp.solutions.hands.Hands(max_num_hands=2, min_detection_confidence=MIN_DETECTION_CONFIDENCE, min_tracking_confidence=MIN_TRACKING_CONFIDENCE) as hands:
            while cap.isOpened():
                ok, frame = cap.read()
                if not ok: break
                frame = cv2.flip(frame,1)
                result = hands.process(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB))
                detected = result.multi_hand_landmarks or []
                world = result.multi_hand_world_landmarks or []
                gesture, fingers = classify(world[0].landmark if len(world)==1 and len(detected)==1 else None)
                mode = gate.update(gesture)
                for hand in detected:
                    mp.solutions.drawing_utils.draw_landmarks(frame,hand,mp.solutions.hands.HAND_CONNECTIONS)
                cv2.putText(frame,f'{gesture} | {mode}',(15,35),cv2.FONT_HERSHEY_SIMPLEX,.8,(0,0,255) if mode=='LOCKED' else (0,255,0),2)
                cv2.putText(frame,str([int(x) for x in fingers]),(15,70),cv2.FONT_HERSHEY_SIMPLEX,.7,(255,255,255),2)
                cv2.imshow('Member 1 - Gesture Demo',frame)
                if cv2.waitKey(1)&255 in (27,ord('q')): break
    finally:
        cap.release()
        cv2.destroyAllWindows()

if __name__=='__main__': main()
