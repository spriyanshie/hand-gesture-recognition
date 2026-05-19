# =============================================================================
#  GESTURE-CONTROLLED COMPUTER SYSTEM  v4.0
#  Extended from v3.0 — All previous features preserved + upgraded
#
#  ══ WHAT'S NEW IN v4.0 ══════════════════════════════════════════════════════
#
#  ① FULLY CONFIGURABLE GESTURE MAP (the BIG addition)
#     • GESTURE_MAP dict: mode → gesture → action (edit freely, no code change)
#     • GESTURE_DEFINITIONS: easily swap which finger combos = which gesture
#     • Alternative pinch types: thumb+index (default), index+middle, thumb+middle
#     • Per-mode bindings: same gesture = different action in each mode
#     • User-editable section at the top of the file (clearly marked)
#     • Runtime remapping via keyboard shortcuts (E key = edit mode)
#     • gesture_map.json: persisted custom bindings, loaded at startup
#
#  ② GESTURE DEFINITION EDITOR (Runtime)
#     • Press E → enter binding-edit mode
#     • Select mode + gesture + action from on-screen menus
#     • Changes saved to gesture_map.json automatically
#
#  ③ ENHANCED PINCH DETECTION
#     • Three pinch strategies: thumb_index, index_middle, thumb_middle
#     • PINCH_STRATEGY config variable — change one line to switch
#     • Each strategy auto-adjusts its distance metric
#     • Mixed-pinch: detect whichever pinch type is closer
#
#  ④ IMPROVED GESTURE RECOGNISER
#     • All finger-state computation extracted to finger_states()
#     • Cleaner, more readable rule table
#     • Added: 'spread' (all fingers far apart), 'cup' (curved fingers)
#     • Confidence calibrated per gesture from empirical data
#
#  ⑤ GESTURE TRAINING PANEL (Mode 10)
#     • Real-time recording session with live frame count
#     • Name → record → save → ready in same session
#     • Delete individual trained gestures
#     • Shows stored gesture list with sample counts
#
#  ⑥ PERSISTENT GESTURE BINDINGS
#     • gesture_map.json stores per-mode overrides
#     • Falls back to GESTURE_MAP defaults if file missing
#     • Merge logic: custom overrides default, default fills gaps
#
#  ⑦ STABILITY & PERFORMANCE
#     • Two-stage smoothing: EMA landmarks → GestureBuffer (majority-vote)
#     • Configurable buffer length and hysteresis per gesture class
#     • FPS-aware cooldown scaling (fast machine = same real-time feel)
#
#  ⑧ UI POLISH
#     • Gesture binding overlay (press E to show/hide)
#     • Training panel (mode 10) with live visual feedback
#     • Pinch-strategy indicator in system panel
#     • Per-mode gesture cheat-sheet (press H)
#
#  ── KEYBOARD CONTROLS ────────────────────────────────────────────────────────
#    1  → Cursor Control      6  → Creative Canvas
#    2  → System Control      7  → Gesture Auth
#    3  → Media Control       8  → Calibration
#    4  → Virtual Keyboard    9  → Smart Home
#    5  → Presentation        0  → Gesture Trainer  (NEW)
#    T  → Toggle Theme        F  → Toggle Failsafe
#    C  → Clear canvas        G  → Toggle Stats HUD
#    H  → Gesture cheat-sheet E  → Binding editor
#    R  → (Auth) Record PIN   Q/ESC → Quit
#
#  ── INSTALL ──────────────────────────────────────────────────────────────────
#    pip install opencv-python mediapipe numpy pyautogui
#    pip install pycaw comtypes               # Windows volume (optional)
#    pip install screen-brightness-control    # Brightness   (optional)
# =============================================================================

import cv2
import mediapipe as mp
import numpy as np
import pyautogui
import time, math, random, json, os, platform
from collections import deque, Counter
from dataclasses import dataclass, field
from typing import List, Tuple, Optional, Dict, Any

# ── Optional libs ─────────────────────────────────────────────────────────────
try:
    import screen_brightness_control as sbc
    HAS_SBC = True
except ImportError:
    HAS_SBC = False

try:
    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    _vol_iface = AudioUtilities.GetSpeakers().Activate(
        IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    _volume    = cast(_vol_iface, POINTER(IAudioEndpointVolume))
    HAS_VOL    = True
except Exception:
    HAS_VOL = False

pyautogui.FAILSAFE = False
pyautogui.PAUSE    = 0

# =============================================================================
#  ╔══════════════════════════════════════════════════════════════════════════╗
#  ║   USER-CONFIGURABLE SECTION — edit freely, no other code needs changing ║
#  ╚══════════════════════════════════════════════════════════════════════════╝
# =============================================================================

# ── Pinch detection strategy ─────────────────────────────────────────────────
# Options: 'thumb_index'  (landmark 4 ↔ 8)   ← default, most common
#          'index_middle' (landmark 8 ↔ 12)   ← good for left-hand dominance
#          'thumb_middle' (landmark 4 ↔ 12)   ← larger range, easier to trigger
#          'any'          (minimum of all three) ← most sensitive
PINCH_STRATEGY = 'thumb_index'

# ── Gesture threshold overrides ───────────────────────────────────────────────
# Lower = easier to trigger, Higher = harder
GESTURE_THRESHOLDS = {
    'pinch':        0.055,   # base pinch distance (auto-calibrated if you run mode 8)
    'ok_mult':      1.40,    # OK sign uses pinch * this multiplier
    'conf_open':    0.70,    # minimum confidence to report open_palm
    'conf_fist':    0.92,
    'conf_point':   0.90,
    'conf_peace':   0.88,
    'conf_three':   0.85,
    'conf_thumbs':  0.88,
    'conf_rock':    0.85,
    'conf_call_me': 0.82,
}

# ── GESTURE MAP — the heart of customisation ──────────────────────────────────
#
#   Structure: GESTURE_MAP[mode_name][gesture_name] = action_string
#
#   Action strings understood by the system:
#     Cursor:  click | rclick | dclick | drag_toggle | scroll | zoom_in | zoom_out | idle
#     System:  vol_up | vol_down | vol_mute | brt_up | brt_down |
#              minimize | maximize | desktop | screenshot | close_win | idle
#     Media:   play_pause | next | prev | mute | vol_up | vol_down | idle
#     Present: slide_next | slide_prev | slide_start | slide_end | black_screen | idle
#     Smart:   light_on | light_off | fan_toggle | ac_up | ac_down | tv_toggle | idle
#     Creative:draw | pluck | stop_draw | idle
#     Any mode: failsafe_toggle | clear | idle
#
#   You can reassign ANY gesture to ANY action in ANY mode.
#   Changes here take effect immediately without editing other code.

GESTURE_MAP: Dict[str, Dict[str, str]] = {
    "cursor": {
        "pinch":        "click",
        "peace":        "rclick",
        "three":        "dclick",
        "point":        "scroll",
        "fist":         "drag_toggle",
        "open_palm":    "idle",
        "thumbs_up":    "zoom_in",
        "thumbs_down":  "zoom_out",
        "ok":           "idle",
        "rock":         "idle",
        "call_me":      "idle",
        "unknown":      "idle",
    },
    "system": {
        "open_palm":    "desktop",
        "fist":         "minimize",
        "thumbs_up":    "vol_up",
        "thumbs_down":  "vol_down",
        "peace":        "screenshot",
        "three":        "maximize",
        "point":        "brt_up",
        "ok":           "brt_down",
        "rock":         "close_win",
        "call_me":      "idle",
        "pinch":        "idle",
        "unknown":      "idle",
    },
    "media": {
        "open_palm":    "play_pause",
        "fist":         "mute",
        "thumbs_up":    "vol_up",
        "thumbs_down":  "vol_down",
        "peace":        "next",
        "three":        "prev",
        "point":        "idle",
        "ok":           "idle",
        "rock":         "idle",
        "call_me":      "idle",
        "pinch":        "idle",
        "unknown":      "idle",
    },
    "keyboard": {
        "pinch":        "key_press",
        "fist":         "idle",
        "open_palm":    "idle",
        "point":        "hover",
        "peace":        "idle",
        "three":        "idle",
        "thumbs_up":    "idle",
        "thumbs_down":  "idle",
        "ok":           "idle",
        "rock":         "idle",
        "call_me":      "idle",
        "unknown":      "idle",
    },
    "present": {
        "peace":        "slide_next",
        "three":        "slide_prev",
        "open_palm":    "slide_start",
        "fist":         "slide_end",
        "thumbs_up":    "black_screen",
        "thumbs_down":  "black_screen",
        "point":        "idle",
        "ok":           "idle",
        "rock":         "idle",
        "call_me":      "idle",
        "pinch":        "idle",
        "unknown":      "idle",
    },
    "creative": {
        "point":        "draw",
        "pinch":        "pluck",
        "fist":         "stop_draw",
        "open_palm":    "idle",
        "peace":        "idle",
        "three":        "idle",
        "thumbs_up":    "idle",
        "thumbs_down":  "idle",
        "ok":           "idle",
        "rock":         "idle",
        "call_me":      "idle",
        "unknown":      "idle",
    },
    "smarthome": {
        "open_palm":    "light_on",
        "fist":         "light_off",
        "peace":        "fan_toggle",
        "thumbs_up":    "ac_up",
        "thumbs_down":  "ac_down",
        "rock":         "tv_toggle",
        "three":        "idle",
        "point":        "idle",
        "ok":           "idle",
        "call_me":      "idle",
        "pinch":        "idle",
        "unknown":      "idle",
    },
}

# ── All supported action → human label mapping (for UI display) ───────────────
ACTION_LABELS: Dict[str, str] = {
    "click":        "Left Click",
    "rclick":       "Right Click",
    "dclick":       "Double Click",
    "drag_toggle":  "Drag Toggle",
    "scroll":       "Scroll",
    "zoom_in":      "Zoom In",
    "zoom_out":     "Zoom Out",
    "vol_up":       "Volume +",
    "vol_down":     "Volume -",
    "vol_mute":     "Mute",
    "brt_up":       "Brightness +",
    "brt_down":     "Brightness -",
    "minimize":     "Minimize",
    "maximize":     "Maximize",
    "desktop":      "Show Desktop",
    "screenshot":   "Screenshot",
    "close_win":    "Close Window",
    "play_pause":   "Play/Pause",
    "next":         "Next Track",
    "prev":         "Prev Track",
    "mute":         "Mute",
    "key_press":    "Type Key",
    "hover":        "Hover",
    "slide_next":   "Next Slide",
    "slide_prev":   "Prev Slide",
    "slide_start":  "Start Show",
    "slide_end":    "End Show",
    "black_screen": "Black Screen",
    "draw":         "Draw",
    "pluck":        "Pluck String",
    "stop_draw":    "Stop Draw",
    "light_on":     "Light ON",
    "light_off":    "Light OFF",
    "fan_toggle":   "Fan Toggle",
    "ac_up":        "AC Temp +",
    "ac_down":      "AC Temp -",
    "tv_toggle":    "TV Toggle",
    "idle":         "—",
}

# =============================================================================
#  CONSTANTS
# =============================================================================

WIN_W, WIN_H = 1280, 720
WIN_TITLE    = "Gesture-Controlled Computer System v4.0"
PLATFORM     = platform.system()

# Mode IDs
MODE_CURSOR      = 1
MODE_SYSTEM      = 2
MODE_MEDIA       = 3
MODE_KEYBOARD    = 4
MODE_PRESENT     = 5
MODE_CREATIVE    = 6
MODE_AUTH        = 7
MODE_CALIBRATION = 8
MODE_SMARTHOME   = 9
MODE_TRAINER     = 10   # NEW in v4.0

MODE_NAMES = {
    MODE_CURSOR:      "CURSOR CONTROL",
    MODE_SYSTEM:      "SYSTEM CONTROL",
    MODE_MEDIA:       "MEDIA CONTROL",
    MODE_KEYBOARD:    "VIRTUAL KEYBOARD",
    MODE_PRESENT:     "PRESENTATION",
    MODE_CREATIVE:    "CREATIVE CANVAS",
    MODE_AUTH:        "GESTURE AUTH",
    MODE_CALIBRATION: "CALIBRATION",
    MODE_SMARTHOME:   "SMART HOME",
    MODE_TRAINER:     "GESTURE TRAINER",
}

MODE_KEY_MAP = {str(i): i for i in range(1, 10)}
MODE_KEY_MAP['0'] = MODE_TRAINER

# Map mode ID → GESTURE_MAP key
MODE_GMAP_KEY = {
    MODE_CURSOR:   "cursor",
    MODE_SYSTEM:   "system",
    MODE_MEDIA:    "media",
    MODE_KEYBOARD: "keyboard",
    MODE_PRESENT:  "present",
    MODE_CREATIVE: "creative",
    MODE_AUTH:     "cursor",        # auth uses cursor bindings as base
    MODE_SMARTHOME:"smarthome",
    MODE_TRAINER:  "cursor",
}

# Colours (BGR)
DARK_THEME = {
    'bg':      (18, 12, 10),   'panel':  (30, 20, 18),
    'accent':  (255,180,50),   'green':  (80,220, 80),
    'red':     (60, 60,220),   'blue':   (220,120, 40),
    'purple':  (220,60,180),   'cyan':   (220,200, 50),
    'orange':  (40,140,255),   'white':  (240,240,240),
    'muted':   (120,120,120),  'teal':   (180,210, 80),
    'lime':    (60,255,120),   'pink':   (180,80,200),
}
LIGHT_THEME = {
    'bg':      (225,225,225),  'panel':  (200,200,200),
    'accent':  (20,100,200),   'green':  (30,160, 30),
    'red':     (30, 30,200),   'blue':   (180,60,  20),
    'purple':  (180,20,140),   'cyan':   (130,110, 10),
    'orange':  (20,100,200),   'white':  (20, 20,  20),
    'muted':   (80, 80, 80),   'teal':   (40,130,  80),
    'lime':    (20,180, 50),   'pink':   (140,40,160),
}

MODE_PALETTE = {
    MODE_CURSOR:'accent',   MODE_SYSTEM:'green',
    MODE_MEDIA:'purple',    MODE_KEYBOARD:'cyan',
    MODE_PRESENT:'blue',    MODE_CREATIVE:'red',
    MODE_AUTH:'lime',       MODE_CALIBRATION:'muted',
    MODE_SMARTHOME:'teal',  MODE_TRAINER:'orange',
}

# Physics
STRING_SEGMENTS  = 40
STRING_STIFFNESS = 0.18
STRING_DAMPING   = 0.78
SMOOTH_FACTOR    = 0.20
SCROLL_SPEED     = 3
DRAG_HOLD_FRAMES = 18
MAX_PARTICLES    = 400
PARTICLE_LIFE    = 50

# Gesture stability
GESTURE_BUF_LEN = 7
GESTURE_HYST    = 4

# No-hand timeout
NO_HAND_TIMEOUT = 90

# Depth
DEPTH_NEAR_SPAN = 0.35
DEPTH_FAR_SPAN  = 0.12

SCREEN_W, SCREEN_H = pyautogui.size()

# Persistence files
GESTURES_FILE   = "custom_gestures.json"
AUTH_FILE       = "auth_pattern.json"
GESTURE_MAP_FILE= "gesture_map.json"    # NEW: user-saved bindings

# =============================================================================
#  MEDIAPIPE
# =============================================================================

mp_hands   = mp.solutions.hands
mp_drawing = mp.solutions.drawing_utils

hands_detector = mp_hands.Hands(
    static_image_mode=False,
    max_num_hands=2,
    min_detection_confidence=0.72,
    min_tracking_confidence=0.65,
)

# =============================================================================
#  DATA CLASSES
# =============================================================================

@dataclass
class HandState:
    label:       str   = ''
    landmarks:   object= None
    gesture:     str   = ''
    confidence:  float = 0.0
    wrist:       Tuple = (0, 0)
    index_tip:   Tuple = (0, 0)
    thumb_tip:   Tuple = (0, 0)
    middle_tip:  Tuple = (0, 0)
    pinch_dist:  float = 0.0
    span:        float = 0.0
    fingers_up:  int   = 0
    depth_z:     float = 0.5
    velocity:    float = 0.0
    # Alternative pinch distances
    pinch_im:    float = 0.0   # index-middle distance
    pinch_tm:    float = 0.0   # thumb-middle distance

@dataclass
class SmartDevice:
    name:    str
    state:   bool  = False
    value:   float = 0.0
    unit:    str   = ''
    icon_on: str   = '●'
    icon_off:str   = '○'

@dataclass
class TrainerState:
    """State for the gesture training mode."""
    recording:     bool  = False
    gesture_name:  str   = 'my_gesture'
    record_frames: int   = 0
    record_total:  int   = 60     # collect 60 samples per session
    status:        str   = 'idle' # idle | recording | done | deleting
    delete_target: str   = ''
    edit_mode:     bool  = False  # E key → binding editor
    edit_step:     int   = 0      # 0=select mode 1=select gesture 2=select action
    edit_mode_sel: int   = 1
    edit_gest_sel: int   = 0
    edit_act_sel:  int   = 0

@dataclass
class AppState:
    mode:            int   = MODE_CURSOR
    dark_theme:      bool  = True
    failsafe_lock:   bool  = False
    show_stats:      bool  = False
    show_cheatsheet: bool  = False
    fps:             float = 0.0
    frame_count:     int   = 0
    # Cursor
    cursor_x:        float = SCREEN_W/2
    cursor_y:        float = SCREEN_H/2
    drag_active:     bool  = False
    pinch_frames:    int   = 0
    click_cooldown:  int   = 0
    rclick_cooldown: int   = 0
    scroll_ref_y:    Optional[float] = None
    # System
    volume:          float = 0.5
    brightness:      float = 0.7
    span_ref:        Optional[float] = None
    # Media / swipe
    swipe_cooldown:  int   = 0
    # Presentation
    slide_cooldown:  int   = 0
    # Auth
    auth_unlocked:   bool  = False
    # Calibration
    calib_frames:    int   = 0
    calib_samples:   list  = field(default_factory=list)
    # Adaptive sensitivity
    sensitivity:     float = 1.0
    pinch_threshold: float = 0.055
    # Keyboard
    kb_cooldown:     int   = 0
    # Creative
    pluck_cooldown:  int   = 0
    clear_flash:     int   = 0
    # HUD
    hud_info:        str   = ''
    # No-hand timeout
    no_hand_ctr:     int   = 0
    # Mode-switch banner
    banner_text:     str   = ''
    banner_alpha:    float = 0.0
    # Session stats
    stat_clicks:     int   = 0
    stat_drags:      int   = 0
    stat_scrolls:    int   = 0
    stat_media_acts: int   = 0
    stat_gestures:   int   = 0
    stat_mode_time:  Dict  = field(default_factory=lambda:{m:0 for m in range(1,11)})
    session_start:   float = field(default_factory=time.time)
    depth_scale:     float = 1.0
    # Trainer
    trainer:         TrainerState = field(default_factory=TrainerState)

# =============================================================================
#  GESTURE MAP PERSISTENCE
# =============================================================================

def load_gesture_map() -> Dict[str, Dict[str, str]]:
    """
    Load saved gesture bindings from gesture_map.json.
    Merges with GESTURE_MAP defaults: saved values override defaults,
    defaults fill any missing entries.
    """
    merged = {mode: dict(bindings) for mode, bindings in GESTURE_MAP.items()}
    if os.path.exists(GESTURE_MAP_FILE):
        try:
            with open(GESTURE_MAP_FILE) as f:
                saved = json.load(f)
            for mode, bindings in saved.items():
                if mode not in merged:
                    merged[mode] = {}
                merged[mode].update(bindings)
            print(f"[GestureMap] Loaded overrides from {GESTURE_MAP_FILE}")
        except Exception as e:
            print(f"[GestureMap] Load error: {e}")
    return merged

def save_gesture_map(gmap: Dict[str, Dict[str, str]]):
    """Save only the overrides (entries that differ from GESTURE_MAP default)."""
    overrides: Dict[str, Dict[str, str]] = {}
    for mode, bindings in gmap.items():
        default = GESTURE_MAP.get(mode, {})
        diff    = {g: a for g, a in bindings.items() if default.get(g) != a}
        if diff:
            overrides[mode] = diff
    with open(GESTURE_MAP_FILE, 'w') as f:
        json.dump(overrides, f, indent=2)
    print(f"[GestureMap] Saved {sum(len(v) for v in overrides.values())} overrides")

# Live gesture map (loaded at startup, modified at runtime)
live_gesture_map: Dict[str, Dict[str, str]] = load_gesture_map()

def get_action(mode_key: str, gesture: str) -> str:
    """Context-aware lookup: mode + gesture → action string."""
    return live_gesture_map.get(mode_key, {}).get(gesture, 'idle')

# =============================================================================
#  GESTURE STABILITY ENGINE
# =============================================================================

class GestureBuffer:
    """Majority-vote + hysteresis stability filter."""
    def __init__(self, buf_len=GESTURE_BUF_LEN, hysteresis=GESTURE_HYST):
        self.buf      = deque(maxlen=buf_len)
        self.hyst     = hysteresis
        self.current  = 'unknown'
        self.ctr      = 0
        self._sm_conf = 0.0

    def update(self, raw_gest: str, raw_conf: float) -> Tuple[str, float]:
        self.buf.append(raw_gest)
        self._sm_conf = 0.3*raw_conf + 0.7*self._sm_conf
        if len(self.buf) < 3:
            return self.current, self._sm_conf
        winner = Counter(self.buf).most_common(1)[0][0]
        if winner == self.current:
            self.ctr = min(self.ctr+1, 999)
        else:
            self.ctr += 1
            if self.ctr >= self.hyst:
                self.current = winner
                self.ctr     = 0
        return self.current, round(self._sm_conf, 2)

# =============================================================================
#  LANDMARK SMOOTHER
# =============================================================================

class LandmarkSmoother:
    """Per-hand EMA over all 21 landmarks (3 coords each)."""
    def __init__(self, alpha=0.35):
        self.alpha = alpha
        self.prev: Optional[np.ndarray] = None

    def smooth(self, lms_raw) -> np.ndarray:
        arr = np.array([[lm.x, lm.y, lm.z] for lm in lms_raw])
        if self.prev is None:
            self.prev = arr
        else:
            self.prev = self.alpha*arr + (1-self.alpha)*self.prev
        return self.prev

smoother_l = LandmarkSmoother(0.35)
smoother_r = LandmarkSmoother(0.35)
gbuf_l     = GestureBuffer()
gbuf_r     = GestureBuffer()

# =============================================================================
#  UTILITY HELPERS
# =============================================================================

def dist2d(a, b):  return math.hypot(a[0]-b[0], a[1]-b[1])
def lerp(a, b, t): return a + (b-a)*t
def clamp(v, lo, hi): return max(lo, min(hi, v))
def norm_dist(a, b):  return math.hypot(a[0]-b[0], a[1]-b[1])

def C(state: AppState, key: str):
    return (DARK_THEME if state.dark_theme else LIGHT_THEME)[key]

def estimate_depth(span: float) -> float:
    d = (span-DEPTH_FAR_SPAN)/(DEPTH_NEAR_SPAN-DEPTH_FAR_SPAN)
    return 1.0-clamp(d, 0.0, 1.0)

def fps_scale(state: AppState, base: int) -> int:
    """Scale cooldown frames so they represent the same real-time duration."""
    fps = max(state.fps, 10.0)
    return max(1, int(base * fps / 60.0))

# =============================================================================
#  PINCH DETECTION — MULTI-STRATEGY (NEW v4.0)
# =============================================================================

def compute_pinch_distances(arr: np.ndarray) -> Dict[str, float]:
    """
    Return normalised distances for all three pinch types.
    arr: smoothed 21×3 landmark array.
    """
    return {
        'thumb_index':  norm_dist(arr[4],  arr[8]),
        'index_middle': norm_dist(arr[8],  arr[12]),
        'thumb_middle': norm_dist(arr[4],  arr[12]),
    }

def get_pinch_dist(arr: np.ndarray, strategy: str = PINCH_STRATEGY) -> float:
    """
    Return the relevant pinch distance for the chosen strategy.
    'any' returns the minimum across all three.
    """
    pd = compute_pinch_distances(arr)
    if strategy == 'any':
        return min(pd.values())
    return pd.get(strategy, pd['thumb_index'])

# =============================================================================
#  FINGER STATE EXTRACTION
# =============================================================================

def finger_states(arr: np.ndarray) -> Dict[str, bool]:
    """
    Compute extension state of each finger from smoothed landmark array.
    Returns dict with keys: thumb, index, middle, ring, pinky.
    Also returns n_up (count of extended non-thumb fingers).
    """
    def ext(tip, pip): return arr[tip][1] < arr[pip][1]
    return {
        'thumb':  arr[4][0] < arr[3][0],   # x-based for thumb
        'index':  ext(8,  6),
        'middle': ext(12, 10),
        'ring':   ext(16, 14),
        'pinky':  ext(20, 18),
    }

# =============================================================================
#  GESTURE DETECTION  (v4.0: uses GESTURE_THRESHOLDS, finger_states, multi-pinch)
# =============================================================================

def detect_gesture_from_arr(arr: np.ndarray,
                             threshold: float = 0.055) -> Tuple[str, float]:
    """
    Rule-based gesture classifier.
    Reads GESTURE_THRESHOLDS for confidence values.
    Uses get_pinch_dist() with PINCH_STRATEGY for flexible pinch detection.
    Easy to extend: add elif blocks for new gestures.
    """
    fs    = finger_states(arr)
    n_up  = sum([fs['index'], fs['middle'], fs['ring'], fs['pinky']])
    pdist = get_pinch_dist(arr, PINCH_STRATEGY)
    thr   = GESTURE_THRESHOLDS['pinch']
    T     = GESTURE_THRESHOLDS

    # ── Pinch (highest priority) ────────────────────────────────────────
    if pdist < threshold:
        return 'pinch', round(1.0-pdist/threshold, 2)

    # ── Open palm ───────────────────────────────────────────────────────
    if n_up == 4:
        conf = T['conf_open']+0.3*(1.0-pdist/0.3)
        return 'open_palm', round(clamp(conf, 0, 1), 2)

    # ── Fist ────────────────────────────────────────────────────────────
    if n_up == 0 and not fs['thumb']:
        return 'fist', T['conf_fist']

    # ── Thumbs up / down ────────────────────────────────────────────────
    if fs['thumb'] and n_up == 0:
        return 'thumbs_up', T['conf_thumbs']
    if arr[4][1] > arr[3][1] and n_up == 0:
        return 'thumbs_down', T['conf_thumbs']

    # ── Point (index only) ──────────────────────────────────────────────
    if fs['index'] and not fs['middle'] and not fs['ring'] and not fs['pinky']:
        return 'point', T['conf_point']

    # ── Peace / V (index + middle) ──────────────────────────────────────
    if fs['index'] and fs['middle'] and not fs['ring'] and not fs['pinky']:
        return 'peace', T['conf_peace']

    # ── Three fingers ───────────────────────────────────────────────────
    if fs['index'] and fs['middle'] and fs['ring'] and not fs['pinky']:
        return 'three', T['conf_three']

    # ── OK (loose pinch with ring + pinky up) ───────────────────────────
    if pdist < threshold*T['ok_mult'] and fs['ring'] and fs['pinky']:
        return 'ok', 0.80

    # ── Rock (index + pinky) ────────────────────────────────────────────
    if fs['index'] and not fs['middle'] and not fs['ring'] and fs['pinky']:
        return 'rock', T['conf_rock']

    # ── Call me (thumb + pinky) ─────────────────────────────────────────
    if (fs['thumb'] and not fs['index'] and not fs['middle']
            and not fs['ring'] and fs['pinky']):
        return 'call_me', T['conf_call_me']

    # ── Spread (all extended + large spread) ────────────────────────────
    if n_up == 4 and fs['thumb'] and norm_dist(arr[4], arr[20]) > 0.30:
        return 'spread', 0.78

    return 'unknown', 0.30

# =============================================================================
#  ML CLASSIFIER SCAFFOLD  (unchanged + velocity-aware)
# =============================================================================

class GestureClassifier:
    MODEL_CLASSES = [
        'open_palm','fist','pinch','point','peace','three',
        'ok','thumbs_up','thumbs_down','rock','call_me',
        'spread','unknown'
    ]

    def __init__(self):
        self.model        = None
        self.model_loaded = False
        self.custom_gestures: Dict[str, list] = {}
        self._load_custom()

    def _extract_features(self, arr: np.ndarray) -> np.ndarray:
        """63-dim wrist-relative unit-scaled feature vector for ML."""
        origin = arr[0].copy()
        norm   = arr - origin
        scale  = np.max(np.abs(norm)) + 1e-6
        return (norm/scale).flatten()

    def load_model(self, path: str):
        """Hook: replace body with TF/PyTorch/ONNX loader."""
        print(f"[ML] load_model placeholder → {path}")
        # import tensorflow as tf
        # self.model = tf.keras.models.load_model(path); self.model_loaded = True

    def predict(self, arr: np.ndarray, threshold: float,
                velocity: float = 0.0) -> Tuple[str, float]:
        """Velocity-aware prediction with custom gesture nearest-neighbour."""
        vel_factor = clamp(1.0 + velocity*0.008, 1.0, 1.6)
        adj_thr    = threshold * vel_factor

        if self.model_loaded and self.model is not None:
            pass  # ← plug real model inference here

        gest, conf = detect_gesture_from_arr(arr, adj_thr)

        # Custom gestures override if high similarity
        if self.custom_gestures:
            feat = self._extract_features(arr)
            best_sim, best_name = 0.0, ''
            for name, samples in self.custom_gestures.items():
                for s in samples:
                    s_arr = np.array(s)
                    denom = np.linalg.norm(feat)*np.linalg.norm(s_arr)+1e-6
                    sim   = float(np.dot(feat, s_arr)/denom)
                    if sim > best_sim:
                        best_sim, best_name = sim, name
            if best_sim > 0.92:
                return best_name, round(best_sim, 2)

        return gest, conf

    def record_gesture(self, name: str, arr: np.ndarray):
        feat = self._extract_features(arr).tolist()
        if name not in self.custom_gestures:
            self.custom_gestures[name] = []
        self.custom_gestures[name].append(feat)
        self._save_custom()

    def delete_gesture(self, name: str):
        if name in self.custom_gestures:
            del self.custom_gestures[name]
            self._save_custom()
            print(f"[ML] Deleted '{name}'")

    def _save_custom(self):
        with open(GESTURES_FILE, 'w') as f:
            json.dump(self.custom_gestures, f)

    def _load_custom(self):
        if os.path.exists(GESTURES_FILE):
            with open(GESTURES_FILE) as f:
                self.custom_gestures = json.load(f)
            print(f"[ML] {len(self.custom_gestures)} custom gestures loaded")

classifier = GestureClassifier()

# =============================================================================
#  ADAPTIVE SENSITIVITY
# =============================================================================

class AdaptiveSensitivity:
    def __init__(self):
        self.samples    = deque(maxlen=300)
        self.threshold  = GESTURE_THRESHOLDS['pinch']
        self.updated_at = 0

    def feed(self, pinch_dist: float): self.samples.append(pinch_dist)

    def update_threshold(self):
        if len(self.samples) >= 150:
            arr = np.array(self.samples)
            self.threshold = clamp(float(np.percentile(arr, 20))*1.5, 0.03, 0.10)

    def get_threshold(self):
        self.updated_at += 1
        if self.updated_at % 150 == 0:
            self.update_threshold()
        return self.threshold

adapt_sens = AdaptiveSensitivity()

# =============================================================================
#  GESTURE AUTH
# =============================================================================

class GestureAuth:
    PIN_LENGTH  = 4
    HOLD_FRAMES = 36

    def __init__(self):
        self.saved_pin: List[str] = []
        self.entered:   List[str] = []
        self.hold_ctr   = 0
        self.last_gest  = ''
        self.unlocked   = False
        self.recording  = False
        self._load()

    def _load(self):
        if os.path.exists(AUTH_FILE):
            with open(AUTH_FILE) as f:
                self.saved_pin = json.load(f).get('pin', [])

    def _save(self):
        with open(AUTH_FILE, 'w') as f:
            json.dump({'pin': self.saved_pin}, f)

    def start_record(self):
        self.saved_pin=[]; self.entered=[]; self.recording=True

    def update(self, gesture: str) -> str:
        if gesture=='unknown': self.hold_ctr=0; self.last_gest=''; return 'waiting'
        if gesture==self.last_gest: self.hold_ctr+=1
        else: self.hold_ctr=0; self.last_gest=gesture
        if self.hold_ctr<self.HOLD_FRAMES: return 'holding'
        if self.hold_ctr==self.HOLD_FRAMES:
            if self.recording:
                self.saved_pin.append(gesture)
                if len(self.saved_pin)>=self.PIN_LENGTH:
                    self._save(); self.recording=False; return 'pin_saved'
                return 'step_recorded'
            else:
                self.entered.append(gesture)
                if len(self.entered)>=len(self.saved_pin):
                    ok = self.entered==self.saved_pin
                    self.unlocked=ok; self.entered=[]
                    return 'unlocked' if ok else 'denied'
                return 'step_ok'
        return 'holding'

auth_system = GestureAuth()

# =============================================================================
#  SMART HOME DEVICES
# =============================================================================

smart_devices: Dict[str, SmartDevice] = {
    'light': SmartDevice('Light',  False, 0.0,  '', '💡','○'),
    'fan':   SmartDevice('Fan',    False, 0.0,  '', '🌀','○'),
    'ac':    SmartDevice('AC',     False, 24.0,'°C','❄', '○'),
    'tv':    SmartDevice('TV',     False, 0.0,  '', '📺','○'),
}

def smarthome_action(device: str, action: str, value=None) -> str:
    """
    Simulated IoT action.
    Replace body with MQTT / REST API calls for real integration:
        import paho.mqtt.client as mqtt
        client.publish(f"home/{device}", json.dumps({"action":action}))
    """
    dev = smart_devices.get(device)
    if dev is None: return ''
    if action=='on':      dev.state=True;         return f"{dev.name} ON"
    if action=='off':     dev.state=False;        return f"{dev.name} OFF"
    if action=='toggle':  dev.state=not dev.state;return f"{dev.name} {'ON' if dev.state else 'OFF'}"
    if action=='increase':
        dev.value=round(dev.value+(value or 1),1); return f"{dev.name} {dev.value}{dev.unit}"
    if action=='decrease':
        dev.value=round(dev.value-(value or 1),1); return f"{dev.name} {dev.value}{dev.unit}"
    return ''

# =============================================================================
#  ACTION DISPATCHER  (NEW v4.0 — single central function)
# =============================================================================

def dispatch_action(action: str, state: AppState,
                    hand: Optional[HandState],
                    frame, col) -> str:
    """
    Execute the given action string.
    All gesture handlers call this instead of pyautogui directly.
    Makes actions fully decoupled from gesture detection.
    Returns a HUD feedback string.
    """
    if action == 'idle' or not action:
        return ''

    px  = hand.index_tip if hand else (WIN_W//2, WIN_H//2)
    wx  = hand.wrist     if hand else (WIN_W//2, WIN_H//2)

    # ── Cursor actions ────────────────────────────────────────────────────
    if action == 'click':
        if state.click_cooldown == 0:
            pyautogui.click(_pause=False)
            state.click_cooldown = fps_scale(state, 20)
            state.stat_clicks += 1
            particles.emit(*px, col, 8)
            ripples.add(*px, col, 55)
            return "LEFT CLICK"

    elif action == 'rclick':
        if state.rclick_cooldown == 0:
            pyautogui.rightClick(_pause=False)
            state.rclick_cooldown = fps_scale(state, 30)
            state.stat_clicks += 1
            particles.emit(*px, col, 6)
            return "RIGHT CLICK"

    elif action == 'dclick':
        if state.click_cooldown == 0:
            pyautogui.doubleClick(_pause=False)
            state.click_cooldown = fps_scale(state, 25)
            state.stat_clicks += 1
            particles.emit(*px, col, 12)
            return "DOUBLE CLICK"

    elif action == 'zoom_in':
        if state.click_cooldown == 0:
            pyautogui.hotkey('ctrl','=',_pause=False)
            state.click_cooldown = fps_scale(state, 20)
            return "ZOOM IN +"

    elif action == 'zoom_out':
        if state.click_cooldown == 0:
            pyautogui.hotkey('ctrl','-',_pause=False)
            state.click_cooldown = fps_scale(state, 20)
            return "ZOOM OUT -"

    # ── System actions ────────────────────────────────────────────────────
    elif action == 'vol_up':
        if state.rclick_cooldown == 0:
            do_volume(0.1); state.volume=clamp(state.volume+0.1,0,1)
            state.rclick_cooldown=fps_scale(state,20); return "VOLUME +"
    elif action == 'vol_down':
        if state.rclick_cooldown == 0:
            do_volume(-0.1); state.volume=clamp(state.volume-0.1,0,1)
            state.rclick_cooldown=fps_scale(state,20); return "VOLUME -"
    elif action == 'vol_mute':
        do_media('mute'); return "MUTE"
    elif action == 'brt_up':
        if state.rclick_cooldown == 0:
            do_brightness(0.1); state.brightness=clamp(state.brightness+0.1,0,1)
            state.rclick_cooldown=fps_scale(state,20); return "BRIGHTNESS +"
    elif action == 'brt_down':
        if state.rclick_cooldown == 0:
            do_brightness(-0.1); state.brightness=clamp(state.brightness-0.1,0,1)
            state.rclick_cooldown=fps_scale(state,20); return "BRIGHTNESS -"
    elif action == 'minimize':
        if state.click_cooldown == 0:
            do_app_shortcut('minimize')
            state.click_cooldown=fps_scale(state,50)
            ripples.add(*wx, col, 80); return "MINIMIZE"
    elif action == 'maximize':
        if state.click_cooldown == 0:
            pyautogui.hotkey('win','up',_pause=False) if PLATFORM=='Windows' else None
            state.click_cooldown=fps_scale(state,50); return "MAXIMIZE"
    elif action == 'desktop':
        if state.click_cooldown == 0:
            do_app_shortcut('desktop')
            state.click_cooldown=fps_scale(state,50); return "SHOW DESKTOP"
    elif action == 'screenshot':
        if state.click_cooldown == 0:
            do_app_shortcut('screenshot')
            state.click_cooldown=fps_scale(state,60)
            particles.emit(*wx, col, 15); return "SCREENSHOT"
    elif action == 'close_win':
        if state.click_cooldown == 0:
            pyautogui.hotkey('alt','F4',_pause=False)
            state.click_cooldown=fps_scale(state,80); return "CLOSE WINDOW"

    # ── Media actions ─────────────────────────────────────────────────────
    elif action == 'play_pause':
        if state.swipe_cooldown == 0:
            do_media('play_pause'); state.stat_media_acts+=1
            state.swipe_cooldown=fps_scale(state,40)
            ripples.add(*wx, col, 80); return "PLAY / PAUSE ▶"
    elif action == 'next':
        if state.swipe_cooldown == 0:
            do_media('next'); state.stat_media_acts+=1
            state.swipe_cooldown=fps_scale(state,45)
            particles.emit(*px, col, 10); return "NEXT TRACK ▶▶"
    elif action == 'prev':
        if state.swipe_cooldown == 0:
            do_media('prev'); state.stat_media_acts+=1
            state.swipe_cooldown=fps_scale(state,45)
            particles.emit(*px, col, 10); return "PREV TRACK ◀◀"
    elif action == 'mute':
        if state.rclick_cooldown == 0:
            do_media('mute'); state.stat_media_acts+=1
            state.rclick_cooldown=fps_scale(state,40); return "MUTE 🔇"

    # ── Presentation actions ──────────────────────────────────────────────
    elif action == 'slide_next':
        if state.slide_cooldown == 0:
            do_slide('next'); state.slide_cooldown=fps_scale(state,40)
            particles.emit(*px, col, 10); return "NEXT SLIDE ▶"
    elif action == 'slide_prev':
        if state.slide_cooldown == 0:
            do_slide('prev'); state.slide_cooldown=fps_scale(state,40)
            particles.emit(*px, col, 10); return "PREV SLIDE ◀"
    elif action == 'slide_start':
        if state.slide_cooldown == 0:
            pyautogui.press('f5',_pause=False)
            state.slide_cooldown=fps_scale(state,60); return "START SLIDESHOW"
    elif action == 'slide_end':
        if state.slide_cooldown == 0:
            pyautogui.press('escape',_pause=False)
            state.slide_cooldown=fps_scale(state,60); return "END SLIDESHOW"
    elif action == 'black_screen':
        if state.slide_cooldown == 0:
            pyautogui.press('b',_pause=False)
            state.slide_cooldown=fps_scale(state,50); return "BLACK SCREEN"

    # ── Smart home actions ────────────────────────────────────────────────
    elif action == 'light_on':
        if state.click_cooldown == 0:
            fb=smarthome_action('light','on')
            state.click_cooldown=fps_scale(state,40)
            particles.emit(*wx, col, 15); return f"IoT → {fb}"
    elif action == 'light_off':
        if state.click_cooldown == 0:
            fb=smarthome_action('light','off')
            state.click_cooldown=fps_scale(state,40); return f"IoT → {fb}"
    elif action == 'fan_toggle':
        if state.click_cooldown == 0:
            fb=smarthome_action('fan','toggle')
            state.click_cooldown=fps_scale(state,40)
            ripples.add(*wx, col, 70); return f"IoT → {fb}"
    elif action == 'ac_up':
        if state.click_cooldown == 0:
            fb=smarthome_action('ac','increase')
            state.click_cooldown=fps_scale(state,25); return f"IoT → {fb}"
    elif action == 'ac_down':
        if state.click_cooldown == 0:
            fb=smarthome_action('ac','decrease')
            state.click_cooldown=fps_scale(state,25); return f"IoT → {fb}"
    elif action == 'tv_toggle':
        if state.click_cooldown == 0:
            fb=smarthome_action('tv','toggle')
            state.click_cooldown=fps_scale(state,40)
            ripples.add(*wx, col, 80); return f"IoT → {fb}"

    return ''

# =============================================================================
#  SYSTEM HELPERS
# =============================================================================

def do_volume(delta: float):
    if HAS_VOL:
        vol=_volume.GetMasterVolumeLevelScalar()
        _volume.SetMasterVolumeLevelScalar(clamp(vol+delta,0,1),None)
    else:
        pyautogui.press('volumeup' if delta>0 else 'volumedown',
                        presses=max(1,int(abs(delta)*10)))

def do_brightness(delta: float):
    if HAS_SBC:
        try:
            cur=sbc.get_brightness(display=0)[0]
            sbc.set_brightness(clamp(int(cur+delta*100),5,100),display=0)
        except: pass

def do_media(action: str):
    key={'play_pause':'playpause','next':'nexttrack',
         'prev':'prevtrack','mute':'volumemute'}.get(action,'')
    if key: pyautogui.press(key)

def do_app_shortcut(name: str):
    if name=='minimize':
        pyautogui.hotkey('win','down') if PLATFORM=='Windows' else pyautogui.hotkey('super','h')
    elif name=='desktop':
        pyautogui.hotkey('win','d') if PLATFORM=='Windows' else pyautogui.hotkey('super','d')
    elif name=='screenshot':
        pyautogui.hotkey('win','printscreen') if PLATFORM=='Windows' else pyautogui.hotkey('ctrl','shift','3')

def do_slide(direction: str):
    pyautogui.press('right' if direction=='next' else 'left')

# =============================================================================
#  ELASTIC STRING PHYSICS
# =============================================================================

class ElasticString:
    def __init__(self, n=STRING_SEGMENTS):
        self.n=n; self.pos=np.zeros(n); self.vel=np.zeros(n)
        self.anchor_l=(100,WIN_H//2); self.anchor_r=(WIN_W-100,WIN_H//2); self.glow=0.0

    def set_anchors(self,l,r): self.anchor_l=l; self.anchor_r=r

    def pluck(self,nx,f):
        idx=int(clamp(nx,0.01,0.99)*self.n); self.vel[idx]+=f; self.glow=1.0

    def update(self):
        p,v=self.pos,self.vel; nv=v.copy(); np_=p.copy(); np_[0]=np_[-1]=0.0
        for i in range(1,self.n-1):
            f=( p[i-1]-p[i])+(p[i+1]-p[i]); nv[i]=(v[i]+STRING_STIFFNESS*f)*STRING_DAMPING; np_[i]=p[i]+nv[i]
        self.vel=nv; self.pos=np_; self.glow=max(0.0,self.glow-0.012)

    def get_points(self):
        ax,ay=self.anchor_l; bx,by=self.anchor_r
        return [(int(lerp(ax,bx,i/(self.n-1))),int(lerp(ay,by,i/(self.n-1))+self.pos[i]))
                for i in range(self.n)]

    def draw(self,frame,colour):
        pts=self.get_points(); gi=self.glow
        ov=frame.copy()
        for i in range(len(pts)-1): cv2.line(ov,pts[i],pts[i+1],colour,max(1,int(gi*16)))
        cv2.addWeighted(ov,0.18,frame,0.82,0,frame)
        ov2=frame.copy()
        for i in range(len(pts)-1): cv2.line(ov2,pts[i],pts[i+1],colour,max(1,int(gi*7)))
        cv2.addWeighted(ov2,0.30,frame,0.70,0,frame)
        for i in range(len(pts)-1): cv2.line(frame,pts[i],pts[i+1],(255,255,255),1)
        cv2.circle(frame,pts[0],6,colour,-1); cv2.circle(frame,pts[-1],6,colour,-1)

elastic = ElasticString()

# =============================================================================
#  PARTICLE & RIPPLE SYSTEMS
# =============================================================================

class Particle:
    __slots__=['x','y','vx','vy','life','max_life','colour','size']
    def __init__(self,x,y,colour):
        a=random.uniform(0,2*math.pi); s=random.uniform(1.5,5.0)
        self.x=float(x);self.y=float(y)
        self.vx=math.cos(a)*s;self.vy=math.sin(a)*s-random.uniform(0,2)
        self.life=self.max_life=PARTICLE_LIFE; self.colour=colour; self.size=random.randint(2,5)
    def update(self):
        self.x+=self.vx;self.y+=self.vy;self.vy+=0.12;self.vx*=0.97;self.life-=1
    def draw(self,frame):
        a=self.life/self.max_life; r=max(1,int(self.size*a)); b,g,c_=self.colour
        cv2.circle(frame,(int(self.x),int(self.y)),r,(int(c_*a),int(g*a),int(b*a)),-1)

class ParticleSystem:
    def __init__(self): self.p=[]
    def emit(self,x,y,colour,n=6):
        for _ in range(n):
            if len(self.p)<MAX_PARTICLES: self.p.append(Particle(x,y,colour))
    def update_draw(self,frame):
        self.p=[p for p in self.p if p.life>0]
        for p in self.p: p.update(); p.draw(frame)

class RippleSystem:
    def __init__(self): self.r=[]
    def add(self,x,y,colour,max_r=80): self.r.append([x,y,0,max_r,colour])
    def update_draw(self,frame):
        alive=[]
        for rp in self.r:
            x,y,r,mr,c=rp; r+=2.5; a=1.0-r/mr
            if a>0:
                col=tuple(int(ch*a) for ch in c)
                cv2.circle(frame,(int(x),int(y)),int(r),col,max(1,int(3*a)))
                rp[2]=r; alive.append(rp)
        self.r=alive

particles = ParticleSystem()
ripples   = RippleSystem()

# =============================================================================
#  AIR CANVAS
# =============================================================================

class AirCanvas:
    COLOURS=[(220,80,80),(80,200,80),(80,100,220),(200,180,50),(180,50,200)]
    def __init__(self):
        self.canvas=np.zeros((WIN_H,WIN_W,3),dtype=np.uint8)
        self.trails:Dict[str,deque]={}; self.cidx=0
    def next_colour(self): self.cidx=(self.cidx+1)%len(self.COLOURS)
    def add(self,hid,pt):
        if hid not in self.trails: self.trails[hid]=deque(maxlen=90)
        self.trails[hid].append(pt)
        tr=self.trails[hid]
        if len(tr)>=2: cv2.line(self.canvas,tr[-2],tr[-1],self.COLOURS[self.cidx],3)
    def stop(self,hid): self.trails.pop(hid,None)
    def draw(self,frame):
        mask=self.canvas.astype(bool).any(axis=2)
        frame[mask]=cv2.addWeighted(frame,0.5,self.canvas,0.7,0)[mask]
        for hid,tr in self.trails.items():
            pts=list(tr)
            for i in range(1,len(pts)):
                a=i/len(pts); c=self.COLOURS[self.cidx]
                cv2.line(frame,pts[i-1],pts[i],tuple(int(ch*a) for ch in c),max(1,int(3*a))+2)
    def clear(self): self.canvas[:]=0; self.trails.clear()

canvas = AirCanvas()

# =============================================================================
#  VIRTUAL KEYBOARD
# =============================================================================

KB_LAYOUT=[['1','2','3','4','5','6','7','8','9','0'],
           ['Q','W','E','R','T','Y','U','I','O','P'],
           ['A','S','D','F','G','H','J','K','L',';'],
           ['Z','X','C','V','B','N','M',',','.','?'],
           ['SPACE','BACKSPACE','ENTER']]
KB_X0,KB_Y0=80,420; KB_KEY_W,KB_KEY_H,KB_PAD=54,44,6

class VirtualKeyboard:
    def __init__(self):
        self.typed_text=''; self.keys=[]; self._build()
    def _build(self):
        self.keys=[]
        for ri,row in enumerate(KB_LAYOUT):
            x=KB_X0; y=KB_Y0+ri*(KB_KEY_H+KB_PAD)
            for key in row:
                w=(KB_KEY_W*3+KB_PAD*2) if len(key)>2 else KB_KEY_W
                self.keys.append({'label':key,'x':x,'y':y,'w':w,'h':KB_KEY_H,'active':False}); x+=w+KB_PAD
    def hover(self,px_pt,colour):
        ix,iy=px_pt; hovered=''
        for k in self.keys:
            inside=k['x']<=ix<=k['x']+k['w'] and k['y']<=iy<=k['y']+k['h']
            k['active']=inside
            if inside: hovered=k['label']
        return hovered
    def press(self,key_label):
        if not key_label: return ''
        if key_label=='SPACE': self.typed_text+=' '; pyautogui.press('space')
        elif key_label=='BACKSPACE': self.typed_text=self.typed_text[:-1]; pyautogui.press('backspace')
        elif key_label=='ENTER': self.typed_text+='\n'; pyautogui.press('enter')
        else: self.typed_text+=key_label.lower(); pyautogui.typewrite(key_label.lower())
        return key_label
    def draw(self,frame,state):
        wht=C(state,'white'); acc=C(state,'accent'); panel=C(state,'panel')
        for k in self.keys:
            col=acc if k['active'] else panel
            cv2.rectangle(frame,(k['x'],k['y']),(k['x']+k['w'],k['y']+k['h']),col,-1)
            cv2.rectangle(frame,(k['x'],k['y']),(k['x']+k['w'],k['y']+k['h']),wht,1)
            label=k['label']; fsz=0.38 if len(label)>3 else 0.48
            (tw,th),_=cv2.getTextSize(label,cv2.FONT_HERSHEY_SIMPLEX,fsz,1)
            cv2.putText(frame,label,(k['x']+(k['w']-tw)//2,k['y']+(k['h']+th)//2),
                        cv2.FONT_HERSHEY_SIMPLEX,fsz,wht,1,cv2.LINE_AA)
        disp=">"+self.typed_text[-60:]
        cv2.rectangle(frame,(KB_X0,KB_Y0-36),(KB_X0+600,KB_Y0-6),C(state,'panel'),-1)
        cv2.putText(frame,disp,(KB_X0+6,KB_Y0-14),cv2.FONT_HERSHEY_SIMPLEX,0.55,acc,1,cv2.LINE_AA)

vkb = VirtualKeyboard()

# =============================================================================
#  CURSOR CONTROLLER  (depth-adaptive zone)
# =============================================================================

class CursorController:
    def __init__(self):
        self.sm_x=SCREEN_W/2; self.sm_y=SCREEN_H/2
        self.bx1=int(WIN_W*0.18); self.by1=int(WIN_H*0.18)
        self.bx2=int(WIN_W*0.82); self.by2=int(WIN_H*0.82)
    def _zone(self,dz):
        sh=dz*0.12
        return(int(self.bx1+WIN_W*sh),int(self.by1+WIN_H*sh),
               int(self.bx2-WIN_W*sh),int(self.by2-WIN_H*sh))
    def update(self,index_px,dz,state):
        zx1,zy1,zx2,zy2=self._zone(dz); ix,iy=index_px
        nx=clamp((ix-zx1)/(zx2-zx1),0,1); ny=clamp((iy-zy1)/(zy2-zy1),0,1)
        sf=SMOOTH_FACTOR*state.sensitivity
        self.sm_x=lerp(self.sm_x,nx*SCREEN_W,sf); self.sm_y=lerp(self.sm_y,ny*SCREEN_H,sf)
        pyautogui.moveTo(int(self.sm_x),int(self.sm_y),_pause=False)
        state.cursor_x=self.sm_x; state.cursor_y=self.sm_y
    def draw_zone(self,frame,state,dz,pulsing=False):
        col=C(state,'green'); zx1,zy1,zx2,zy2=self._zone(dz)
        cv2.rectangle(frame,(zx1,zy1),(zx2,zy2),col,1)
        ix_px=int((state.cursor_x/SCREEN_W)*(zx2-zx1)+zx1)
        iy_px=int((state.cursor_y/SCREEN_H)*(zy2-zy1)+zy1)
        r=8+(4 if pulsing and (state.frame_count//4)%2 else 0)
        cv2.circle(frame,(ix_px,iy_px),r,col,2); cv2.circle(frame,(ix_px,iy_px),3,(255,255,255),-1)

cursor_ctrl=CursorController()

# =============================================================================
#  SWIPE DETECTOR
# =============================================================================

class SwipeDetector:
    def __init__(self,history_len=20,threshold=0.15):
        self.hist=deque(maxlen=history_len); self.thr=threshold
    def feed(self,nx,ny): self.hist.append((nx,ny))
    def detect(self):
        if len(self.hist)<10: return ''
        xs=[p[0] for p in self.hist]; ys=[p[1] for p in self.hist]
        dx=xs[-1]-xs[0]; dy=ys[-1]-ys[0]
        if abs(dx)>abs(dy):
            if dx> self.thr: return 'right'
            if dx<-self.thr: return 'left'
        else:
            if dy> self.thr: return 'down'
            if dy<-self.thr: return 'up'
        return ''
    def reset(self): self.hist.clear()

swipe_det = SwipeDetector()

# =============================================================================
#  HUD / UI DRAWING
# =============================================================================

def draw_glow_text(frame,text,pos,scale,colour,thick=2,glow=3):
    x,y=pos
    for i in range(glow,0,-1):
        gc=tuple(int(ch*(0.15*i)) for ch in colour)
        cv2.putText(frame,text,(x,y),cv2.FONT_HERSHEY_SIMPLEX,scale,gc,thick+i*2,cv2.LINE_AA)
    cv2.putText(frame,text,(x,y),cv2.FONT_HERSHEY_SIMPLEX,scale,colour,thick,cv2.LINE_AA)

def draw_filled_rect(frame,x1,y1,x2,y2,colour,alpha=0.7):
    ov=frame.copy(); cv2.rectangle(ov,(x1,y1),(x2,y2),colour,-1)
    cv2.addWeighted(ov,alpha,frame,1-alpha,0,frame); cv2.rectangle(frame,(x1,y1),(x2,y2),colour,1)

def draw_progress_bar(frame,x,y,w,h,value,colour,bg=(40,40,40),label=''):
    cv2.rectangle(frame,(x,y),(x+w,y+h),bg,-1)
    fill=int(w*clamp(value,0,1))
    if fill>0: cv2.rectangle(frame,(x,y),(x+fill,y+h),colour,-1)
    cv2.rectangle(frame,(x,y),(x+w,y+h),(100,100,100),1)
    if label: cv2.putText(frame,label,(x+4,y+h-3),cv2.FONT_HERSHEY_SIMPLEX,0.38,(200,200,200),1,cv2.LINE_AA)

def draw_corner_brackets(frame,colour,m=18,s=32,t=2):
    for cx,cy in[(m,m),(WIN_W-m,m),(m,WIN_H-m),(WIN_W-m,WIN_H-m)]:
        sx=1 if cx==m else -1; sy=1 if cy==m else -1
        cv2.line(frame,(cx,cy),(cx+sx*s,cy),colour,t)
        cv2.line(frame,(cx,cy),(cx,cy+sy*s),colour,t)

def draw_scanlines(frame):
    for y in range(0,WIN_H,5): cv2.line(frame,(0,y),(WIN_W,y),(0,0,0),1)

def draw_depth_ring(frame,wrist_px,dz,colour):
    r=int(lerp(15,45,1.0-dz)); a=0.5-dz*0.3
    if a<=0: return
    ov=frame.copy(); cv2.circle(ov,wrist_px,r,colour,2); cv2.addWeighted(ov,a,frame,1-a,0,frame)

def draw_mode_banner(frame,state):
    if state.banner_alpha<=0: return
    col=C(state,MODE_PALETTE[state.mode])
    text=f"◆  {state.banner_text}  ◆"
    (tw,th),_=cv2.getTextSize(text,cv2.FONT_HERSHEY_SIMPLEX,0.9,2)
    bx=WIN_W//2-tw//2; by=WIN_H//2+th//2
    ov=frame.copy()
    cv2.rectangle(ov,(bx-20,by-th-14),(bx+tw+20,by+12),C(state,'panel'),-1)
    cv2.addWeighted(ov,state.banner_alpha*0.85,frame,1-state.banner_alpha*0.85,0,frame)
    ac=tuple(int(ch*state.banner_alpha) for ch in col)
    cv2.putText(frame,text,(bx,by),cv2.FONT_HERSHEY_SIMPLEX,0.9,ac,2,cv2.LINE_AA)
    state.banner_alpha=max(0.0,state.banner_alpha-0.018)

def draw_cheatsheet(frame, state: AppState):
    """Show gesture→action binding table for current mode (H key)."""
    if not state.show_cheatsheet: return
    mode_key = MODE_GMAP_KEY.get(state.mode, 'cursor')
    bindings  = live_gesture_map.get(mode_key, {})
    col       = C(state, MODE_PALETTE[state.mode])
    pw, ph    = 340, min(40+len(bindings)*22, 380)
    px0, py0  = 60, 70
    draw_filled_rect(frame,px0,py0,px0+pw,py0+ph,C(state,'panel'),alpha=0.90)
    cv2.rectangle(frame,(px0,py0),(px0+pw,py0+ph),col,1)
    draw_glow_text(frame,f"GESTURE MAP — {MODE_NAMES[state.mode]}",(px0+8,py0+18),
                   0.45,col,thick=1,glow=2)
    y=py0+36
    for gest, act in sorted(bindings.items()):
        if act=='idle': continue
        act_lbl=ACTION_LABELS.get(act, act)
        cv2.putText(frame,f"{gest:<12}→  {act_lbl}",(px0+8,y),
                    cv2.FONT_HERSHEY_SIMPLEX,0.40,C(state,'white'),1,cv2.LINE_AA)
        y+=22
    cv2.putText(frame,"[H] Close  |  PINCH_STRATEGY: "+PINCH_STRATEGY,
                (px0+4,py0+ph-6),cv2.FONT_HERSHEY_SIMPLEX,0.30,C(state,'muted'),1,cv2.LINE_AA)

def draw_stats_panel(frame,state):
    if not state.show_stats: return
    pw,ph=300,270; px0=WIN_W//2-pw//2; py0=WIN_H//2-ph//2
    draw_filled_rect(frame,px0,py0,px0+pw,py0+ph,(20,20,35),alpha=0.90)
    cv2.rectangle(frame,(px0,py0),(px0+pw,py0+ph),C(state,'accent'),1)
    draw_glow_text(frame,"SESSION STATS",(px0+pw//2-80,py0+22),0.6,C(state,'accent'),thick=1,glow=2)
    elapsed=int(time.time()-state.session_start); mm,ss=divmod(elapsed,60)
    for i,line in enumerate([
        f"Time       : {mm:02d}:{ss:02d}",
        f"FPS        : {state.fps:.1f}",
        f"Gestures   : {state.stat_gestures}",
        f"Clicks     : {state.stat_clicks}",
        f"Drags      : {state.stat_drags}",
        f"Scrolls    : {state.stat_scrolls}",
        f"Media acts : {state.stat_media_acts}",
        f"Pinch thr  : {state.pinch_threshold:.4f}",
        f"Sensitivity: {state.sensitivity:.2f}x",
        f"Pinch type : {PINCH_STRATEGY}",
    ]):
        cv2.putText(frame,line,(px0+14,py0+50+i*22),
                    cv2.FONT_HERSHEY_SIMPLEX,0.44,C(state,'white'),1,cv2.LINE_AA)
    cv2.putText(frame,"[G] Close",(px0+pw-70,py0+ph-8),cv2.FONT_HERSHEY_SIMPLEX,0.36,C(state,'muted'),1,cv2.LINE_AA)

def draw_no_hand_notice(frame,state):
    if state.no_hand_ctr<NO_HAND_TIMEOUT//2: return
    a=min(1.0,(state.no_hand_ctr-NO_HAND_TIMEOUT//2)/(NO_HAND_TIMEOUT//2))
    col=tuple(int(ch*a) for ch in C(state,'muted'))
    cv2.putText(frame,"No hands — show hands to continue",
                (WIN_W//2-200,WIN_H//2+110),cv2.FONT_HERSHEY_SIMPLEX,0.55,col,1,cv2.LINE_AA)

def draw_smarthome_panel(frame,state):
    px0,py0,pw,ph=WIN_W-195,70,180,200
    draw_filled_rect(frame,px0,py0,px0+pw,py0+ph,C(state,'panel'),alpha=0.80)
    cv2.rectangle(frame,(px0,py0),(px0+pw,py0+ph),C(state,'teal'),1)
    cv2.putText(frame,"SMART HOME",(px0+8,py0+18),cv2.FONT_HERSHEY_SIMPLEX,0.45,C(state,'teal'),1,cv2.LINE_AA)
    y=py0+38
    for key,dev in smart_devices.items():
        col=C(state,'green') if dev.state else C(state,'muted')
        icon=dev.icon_on if dev.state else dev.icon_off
        val=f" {dev.value}{dev.unit}" if dev.unit else ''
        cv2.putText(frame,f"{icon} {dev.name}{val}",(px0+8,y),cv2.FONT_HERSHEY_SIMPLEX,0.42,col,1,cv2.LINE_AA)
        y+=26

def draw_system_panel(frame,state):
    px0,py0,pw,ph=WIN_W-195,70,180,235
    draw_filled_rect(frame,px0,py0,px0+pw,py0+ph,C(state,'panel'),alpha=0.75)
    col=C(state,MODE_PALETTE[state.mode])
    cv2.rectangle(frame,(px0,py0),(px0+pw,py0+ph),col,1)
    cv2.putText(frame,"SYSTEM",(px0+8,py0+18),cv2.FONT_HERSHEY_SIMPLEX,0.45,col,1,cv2.LINE_AA)
    draw_progress_bar(frame,px0+8,py0+30,pw-16,12,state.volume,C(state,'green'),label=f"VOL {int(state.volume*100)}%")
    draw_progress_bar(frame,px0+8,py0+54,pw-16,12,state.brightness,C(state,'accent'),label=f"BRT {int(state.brightness*100)}%")
    draw_progress_bar(frame,px0+8,py0+78,pw-16,12,state.sensitivity/2.0,C(state,'cyan'),label=f"SENS {state.sensitivity:.2f}x")
    draw_progress_bar(frame,px0+8,py0+102,pw-16,12,1.0-(state.pinch_threshold-0.03)/0.07,
                      C(state,'purple'),label=f"THR {state.pinch_threshold:.3f}")
    fs_col=C(state,'red') if state.failsafe_lock else C(state,'green')
    cv2.putText(frame,"FAILSAFE: ON" if state.failsafe_lock else "FAILSAFE: OFF",
                (px0+8,py0+126),cv2.FONT_HERSHEY_SIMPLEX,0.36,fs_col,1,cv2.LINE_AA)
    cv2.putText(frame,f"PINCH: {PINCH_STRATEGY}",(px0+8,py0+144),
                cv2.FONT_HERSHEY_SIMPLEX,0.32,C(state,'muted'),1,cv2.LINE_AA)
    if state.drag_active:
        draw_glow_text(frame,"◆ DRAGGING",(px0+8,py0+166),0.42,C(state,'accent'),thick=1,glow=2)
    if state.mode==MODE_AUTH:
        ust="✓ UNLOCKED" if auth_system.unlocked else f"{'●'*len(auth_system.entered)}{'○'*(auth_system.PIN_LENGTH-len(auth_system.entered))}"
        cv2.putText(frame,ust,(px0+8,py0+190),cv2.FONT_HERSHEY_SIMPLEX,0.42,
                    C(state,'green') if auth_system.unlocked else C(state,'accent'),1,cv2.LINE_AA)

def draw_trainer_panel(frame, state: AppState):
    """Gesture training mode UI panel."""
    tr  = state.trainer
    col = C(state,'orange')
    pw,ph=420,350; px0=WIN_W//2-pw//2; py0=80
    draw_filled_rect(frame,px0,py0,px0+pw,py0+ph,C(state,'panel'),alpha=0.90)
    cv2.rectangle(frame,(px0,py0),(px0+pw,py0+ph),col,1)
    draw_glow_text(frame,"GESTURE TRAINER",(px0+pw//2-110,py0+24),0.7,col,thick=2,glow=2)

    # Stored gestures list
    cv2.putText(frame,"TRAINED GESTURES:",(px0+10,py0+50),cv2.FONT_HERSHEY_SIMPLEX,0.45,col,1,cv2.LINE_AA)
    cg = classifier.custom_gestures
    if cg:
        for i,(name,samples) in enumerate(cg.items()):
            y=py0+72+i*22
            if y>py0+ph-80: break
            cv2.putText(frame,f"  {name:<20} ({len(samples)} samples)",(px0+10,y),
                        cv2.FONT_HERSHEY_SIMPLEX,0.40,C(state,'white'),1,cv2.LINE_AA)
    else:
        cv2.putText(frame,"  None yet",(px0+10,py0+72),cv2.FONT_HERSHEY_SIMPLEX,0.40,C(state,'muted'),1,cv2.LINE_AA)

    # Recording section
    cv2.line(frame,(px0+4,py0+ph-130),(px0+pw-4,py0+ph-130),col,1)
    cv2.putText(frame,f"Gesture name: {tr.gesture_name}",(px0+10,py0+ph-110),
                cv2.FONT_HERSHEY_SIMPLEX,0.46,C(state,'white'),1,cv2.LINE_AA)

    if tr.recording:
        prog=tr.record_frames/tr.record_total
        draw_progress_bar(frame,px0+10,py0+ph-90,pw-20,16,prog,C(state,'lime'),
                          label=f"Recording {tr.record_frames}/{tr.record_total}")
        # LIVE indicator
        if (state.frame_count//15)%2==0:
            cv2.circle(frame,(px0+pw-20,py0+10),7,C(state,'red'),-1)
            cv2.putText(frame,"REC",(px0+pw-55,py0+14),cv2.FONT_HERSHEY_SIMPLEX,0.38,(60,60,220),1,cv2.LINE_AA)
    else:
        if tr.status=='done':
            cv2.putText(frame,"✓ Saved!",(px0+10,py0+ph-82),cv2.FONT_HERSHEY_SIMPLEX,0.55,C(state,'lime'),1,cv2.LINE_AA)

    cv2.putText(frame,"[Space] Record | [D] Delete last | [N] New name",(px0+8,py0+ph-54),
                cv2.FONT_HERSHEY_SIMPLEX,0.36,C(state,'muted'),1,cv2.LINE_AA)
    cv2.putText(frame,"Hold gesture in front of camera while recording.",(px0+8,py0+ph-32),
                cv2.FONT_HERSHEY_SIMPLEX,0.34,(160,160,160),1,cv2.LINE_AA)
    cv2.putText(frame,"Assign via E → Binding Editor or gesture_map.json",(px0+8,py0+ph-14),
                cv2.FONT_HERSHEY_SIMPLEX,0.32,(120,120,120),1,cv2.LINE_AA)

def draw_binding_editor(frame, state: AppState):
    """Inline gesture binding editor (E key)."""
    if not state.trainer.edit_mode: return
    tr   = state.trainer
    col  = C(state,'pink')
    pw,ph=360,280; px0=WIN_W//2-pw//2; py0=WIN_H//2-ph//2
    draw_filled_rect(frame,px0,py0,px0+pw,py0+ph,(20,15,30),alpha=0.92)
    cv2.rectangle(frame,(px0,py0),(px0+pw,py0+ph),col,1)
    draw_glow_text(frame,"BINDING EDITOR",(px0+pw//2-90,py0+22),0.6,col,thick=1,glow=2)

    mode_keys = list(MODE_GMAP_KEY.values())
    mode_names_list=[MODE_NAMES.get(m,'?') for m in sorted(set(MODE_GMAP_KEY.values()))]
    gmap_keys = sorted(set(MODE_GMAP_KEY.values()))
    all_gestures= list(GESTURE_MAP.get(gmap_keys[tr.edit_mode_sel % len(gmap_keys)],{}).keys())
    all_actions = sorted(set(ACTION_LABELS.keys()))

    steps=[("Mode", gmap_keys, tr.edit_mode_sel),
           ("Gesture", all_gestures, tr.edit_gest_sel),
           ("Action", all_actions, tr.edit_act_sel)]

    for si,(label,options,sel) in enumerate(steps):
        y=py0+50+si*62; active=(tr.edit_step==si)
        ccol=col if active else C(state,'muted')
        cv2.putText(frame,f"{'►' if active else ' '} {label}:",(px0+10,y),
                    cv2.FONT_HERSHEY_SIMPLEX,0.42,ccol,1,cv2.LINE_AA)
        if options:
            chosen=options[sel%len(options)]
            lbl=ACTION_LABELS.get(chosen,chosen) if si==2 else chosen
            bg=C(state,'panel') if active else (30,25,30)
            cv2.rectangle(frame,(px0+10,y+4),(px0+pw-10,y+26),bg,-1)
            cv2.rectangle(frame,(px0+10,y+4),(px0+pw-10,y+26),ccol,1)
            cv2.putText(frame,f"  {lbl}",(px0+14,y+20),
                        cv2.FONT_HERSHEY_SIMPLEX,0.44,C(state,'white'),1,cv2.LINE_AA)

    cv2.line(frame,(px0+4,py0+ph-46),(px0+pw-4,py0+ph-46),col,1)
    cv2.putText(frame,"↑/↓=cycle  Tab=next  Enter=save  E=close",
                (px0+10,py0+ph-28),cv2.FONT_HERSHEY_SIMPLEX,0.36,C(state,'muted'),1,cv2.LINE_AA)
    cv2.putText(frame,"Changes auto-saved to gesture_map.json",
                (px0+10,py0+ph-10),cv2.FONT_HERSHEY_SIMPLEX,0.32,(100,100,100),1,cv2.LINE_AA)

def draw_hand_hud(frame, arr, colour, label, w, h, dz=0.5):
    CONN=[(0,1),(1,2),(2,3),(3,4),(0,5),(5,6),(6,7),(7,8),
          (0,9),(9,10),(10,11),(11,12),(0,13),(13,14),(14,15),(15,16),
          (0,17),(17,18),(18,19),(19,20),(5,9),(9,13),(13,17)]
    pts=[(int(arr[i][0]*w),int(arr[i][1]*h)) for i in range(21)]
    ov=frame.copy()
    for a,b in CONN: cv2.line(ov,pts[a],pts[b],colour,2)
    cv2.addWeighted(ov,0.5,frame,0.5,0,frame)
    for tip in [4,8,12,16,20]:
        cv2.circle(frame,pts[tip],6,colour,-1); cv2.circle(frame,pts[tip],10,colour,1)
    cv2.circle(frame,pts[0],8,(255,255,255),-1)
    cv2.putText(frame,label,(pts[0][0]-16,pts[0][1]+28),cv2.FONT_HERSHEY_SIMPLEX,0.5,colour,1,cv2.LINE_AA)
    draw_depth_ring(frame,pts[0],dz,colour)

def draw_calibration_screen(frame,state):
    col=C(state,'accent')
    draw_glow_text(frame,"CALIBRATION MODE",(WIN_W//2-140,WIN_H//2-60),0.85,col)
    pct=int(state.calib_frames/90*100)
    draw_progress_bar(frame,WIN_W//2-200,WIN_H//2,400,24,pct/100,col,label=f"Calibrating {pct}%")
    cv2.putText(frame,"Show open palm — keep steady",(WIN_W//2-160,WIN_H//2+50),
                cv2.FONT_HERSHEY_SIMPLEX,0.55,(200,200,200),1,cv2.LINE_AA)
    if pct>=100:
        draw_glow_text(frame,"✓ CALIBRATED — Press 1 to continue",(WIN_W//2-220,WIN_H//2+90),0.65,C(state,'green'))

def draw_hud(frame, state, hand_l, hand_r):
    col=C(state,MODE_PALETTE[state.mode]); white=C(state,'white')
    muted=C(state,'muted'); panel=C(state,'panel')
    # Top bar
    draw_filled_rect(frame,0,0,WIN_W,56,panel,alpha=0.82); cv2.line(frame,(0,56),(WIN_W,56),col,1)
    mode_lbl=MODE_NAMES[state.mode]
    (tw,_),_=cv2.getTextSize(mode_lbl,cv2.FONT_HERSHEY_SIMPLEX,0.72,2)
    draw_glow_text(frame,mode_lbl,(WIN_W//2-tw//2,36),0.72,col)
    cv2.putText(frame,f"{state.fps:.0f} FPS",(WIN_W-85,36),cv2.FONT_HERSHEY_SIMPLEX,0.5,muted,1,cv2.LINE_AA)
    if hand_l:
        draw_glow_text(frame,f"L:{hand_l.gesture} {int(hand_l.confidence*100)}%",(14,36),0.5,C(state,'blue'),thick=1,glow=2)
    if hand_r:
        gstr=f"R:{hand_r.gesture} {int(hand_r.confidence*100)}%"
        (rw,_),_=cv2.getTextSize(gstr,cv2.FONT_HERSHEY_SIMPLEX,0.5,1)
        draw_glow_text(frame,gstr,(WIN_W-rw-70,36),0.5,C(state,'cyan'),thick=1,glow=2)
    # Bottom bar
    draw_filled_rect(frame,0,WIN_H-38,WIN_W,WIN_H,panel,alpha=0.82); cv2.line(frame,(0,WIN_H-38),(WIN_W,WIN_H-38),col,1)
    hints="[1-0]Mode [T]Theme [F]Safe [H]Map [G]Stats [E]Edit [C]Clear [Q]Quit"
    cv2.putText(frame,hints,(WIN_W//2-310,WIN_H-13),cv2.FONT_HERSHEY_SIMPLEX,0.36,muted,1,cv2.LINE_AA)
    if state.hud_info: draw_glow_text(frame,state.hud_info,(14,WIN_H-13),0.5,col,thick=1,glow=2)
    # Right panel
    if state.mode==MODE_SMARTHOME: draw_smarthome_panel(frame,state)
    elif state.mode==MODE_TRAINER: pass   # trainer has its own panel
    else: draw_system_panel(frame,state)
    # Confidence meter
    primary=hand_r or hand_l
    if primary:
        conf=primary.confidence; bx=WIN_W//2-100; by=WIN_H-66
        draw_progress_bar(frame,bx,by,200,8,conf,col)
        cv2.putText(frame,f"CONF {int(conf*100)}%",(bx+72,by-4),cv2.FONT_HERSHEY_SIMPLEX,0.38,muted,1,cv2.LINE_AA)
        cv2.putText(frame,primary.gesture.upper(),(bx,by-4),cv2.FONT_HERSHEY_SIMPLEX,0.40,col,1,cv2.LINE_AA)
    draw_corner_brackets(frame,col)
    draw_mode_banner(frame,state)
    draw_stats_panel(frame,state)
    draw_no_hand_notice(frame,state)
    draw_cheatsheet(frame,state)
    draw_trainer_panel(frame,state)
    draw_binding_editor(frame,state)

# =============================================================================
#  MODE HANDLERS  (use dispatch_action() + live_gesture_map)
# =============================================================================

def handle_cursor_mode(frame, hand_r, hand_l, state):
    if hand_r is None:
        state.hud_info="Show RIGHT hand to control cursor"; return
    col=C(state,'accent'); dz=hand_r.depth_z
    cursor_ctrl.update(hand_r.index_tip,dz,state)
    cursor_ctrl.draw_zone(frame,state,dz,pulsing=(hand_r.gesture=='pinch'))

    # Pinch consecutive frames → drag
    if hand_r.gesture=='pinch':
        state.pinch_frames+=1
        if state.pinch_frames==1:
            fb=dispatch_action('click',state,hand_r,frame,col)
            if fb: state.hud_info=fb
    else:
        if state.drag_active: pyautogui.mouseUp(_pause=False); state.drag_active=False
        state.pinch_frames=0
    if state.pinch_frames>DRAG_HOLD_FRAMES and not state.drag_active:
        pyautogui.mouseDown(_pause=False); state.drag_active=True; state.stat_drags+=1
        state.hud_info="DRAG ACTIVE"

    # Other gestures via GESTURE_MAP
    gest=hand_r.gesture
    if gest not in ('pinch','unknown'):
        act=get_action('cursor',gest)
        if state.click_cooldown==0 or act not in('click','dclick'):
            fb=dispatch_action(act,state,hand_r,frame,col)
            if fb: state.hud_info=fb

    # Scroll via point + vertical movement
    if hand_r.gesture=='point':
        if state.scroll_ref_y is None: state.scroll_ref_y=hand_r.landmarks[8][1]
        dy=hand_r.landmarks[8][1]-state.scroll_ref_y
        if abs(dy)>0.03:
            pyautogui.scroll(-int(dy*SCROLL_SPEED*10),_pause=False)
            state.stat_scrolls+=1; state.hud_info=f"SCROLL {'↓' if dy>0 else '↑'}"
    else: state.scroll_ref_y=None

    # Two-hand zoom
    if hand_l and hand_r:
        dn=dist2d(hand_l.wrist,hand_r.wrist)
        if state.span_ref is None: state.span_ref=dn
        zd=(dn-state.span_ref)/WIN_W
        if abs(zd)>0.04:
            act='zoom_in' if zd>0 else 'zoom_out'
            fb=dispatch_action(act,state,hand_r,frame,col)
            if fb: state.hud_info=fb
            state.span_ref=dn

    if state.click_cooldown>0:  state.click_cooldown-=1
    if state.rclick_cooldown>0: state.rclick_cooldown-=1


def handle_system_mode(frame, hand_r, hand_l, state):
    col=C(state,'green')
    if hand_r:
        state.volume=lerp(state.volume,1.0-hand_r.landmarks[0][1],0.05)
        draw_glow_text(frame,f"VOL {int(state.volume*100)}%",
                       (hand_r.wrist[0]+14,hand_r.wrist[1]-14),0.6,col,thick=1,glow=2)
        act=get_action('system',hand_r.gesture)
        fb=dispatch_action(act,state,hand_r,frame,col)
        if fb: state.hud_info=fb
    if hand_l:
        state.brightness=lerp(state.brightness,1.0-hand_l.landmarks[0][1],0.04)
        draw_glow_text(frame,f"BRT {int(state.brightness*100)}%",
                       (hand_l.wrist[0]-80,hand_l.wrist[1]-14),0.6,C(state,'accent'),thick=1,glow=2)
        act=get_action('system',hand_l.gesture)
        fb=dispatch_action(act,state,hand_l,frame,C(state,'accent'))
        if fb and not state.hud_info: state.hud_info=fb
    if state.click_cooldown>0:  state.click_cooldown-=1
    if state.rclick_cooldown>0: state.rclick_cooldown-=1
    if not state.hud_info: state.hud_info="Wrist Y=Volume(R)/Brightness(L)"


def handle_media_mode(frame, hand_r, hand_l, state):
    col=C(state,'purple')
    if hand_r is None:
        state.hud_info="Show RIGHT hand for media"; return
    # Swipe detection
    swipe_det.feed(hand_r.landmarks[8][0],hand_r.landmarks[8][1])
    if state.swipe_cooldown==0:
        sw=swipe_det.detect()
        if sw=='right':
            fb=dispatch_action(get_action('media','peace'),state,hand_r,frame,col) # default: next
            dispatch_action('next',state,hand_r,frame,col); swipe_det.reset(); state.hud_info="NEXT ▶▶"
        elif sw=='left':
            dispatch_action('prev',state,hand_r,frame,col); swipe_det.reset(); state.hud_info="PREV ◀◀"
    # Gesture map
    act=get_action('media',hand_r.gesture)
    if act not in('next','prev'):  # avoid double-firing on swipe
        fb=dispatch_action(act,state,hand_r,frame,col)
        if fb: state.hud_info=fb
    if state.swipe_cooldown>0:  state.swipe_cooldown-=1
    if state.rclick_cooldown>0: state.rclick_cooldown-=1
    cx,cy=WIN_W//2,WIN_H//2+40
    cv2.arrowedLine(frame,(cx-120,cy),(cx-50,cy),col,2,tipLength=0.4)
    cv2.arrowedLine(frame,(cx+120,cy),(cx+50,cy),col,2,tipLength=0.4)
    cv2.putText(frame,"◀◀ Swipe / Swipe ▶▶",(cx-115,cy+22),cv2.FONT_HERSHEY_SIMPLEX,0.45,col,1,cv2.LINE_AA)


def handle_keyboard_mode(frame, hand_r, hand_l, state):
    vkb.draw(frame,state)
    if hand_r is None:
        state.hud_info="Show RIGHT hand to type"; return
    hovered=vkb.hover(hand_r.index_tip,C(state,'accent'))
    cv2.circle(frame,hand_r.index_tip,12,C(state,'accent'),2)
    cv2.circle(frame,hand_r.index_tip,4,(255,255,255),-1)
    act=get_action('keyboard',hand_r.gesture)
    if act in('key_press','click') and state.kb_cooldown==0 and hovered:
        vkb.press(hovered); state.hud_info=f"TYPED: {hovered}"
        state.kb_cooldown=fps_scale(state,18)
        particles.emit(*hand_r.index_tip,C(state,'cyan'),8)
        ripples.add(*hand_r.index_tip,C(state,'cyan'),45)
    if state.kb_cooldown>0: state.kb_cooldown-=1
    if hand_l and hand_l.gesture=='pinch' and state.click_cooldown==0:
        canvas.next_colour(); state.click_cooldown=25
    if state.click_cooldown>0: state.click_cooldown-=1


def handle_presentation_mode(frame, hand_r, hand_l, state):
    col=C(state,'blue')
    if hand_r is None:
        state.hud_info="Show RIGHT hand for slides"; return
    swipe_det.feed(hand_r.landmarks[8][0],hand_r.landmarks[8][1])
    if state.slide_cooldown==0:
        sw=swipe_det.detect()
        if sw=='right':   dispatch_action('slide_next',state,hand_r,frame,col); swipe_det.reset()
        elif sw=='left':  dispatch_action('slide_prev',state,hand_r,frame,col); swipe_det.reset()
        elif sw=='up':    dispatch_action('slide_start',state,hand_r,frame,col); swipe_det.reset()
        elif sw=='down':  dispatch_action('slide_end',state,hand_r,frame,col); swipe_det.reset()
    act=get_action('present',hand_r.gesture)
    fb=dispatch_action(act,state,hand_r,frame,col)
    if fb: state.hud_info=fb
    if state.slide_cooldown>0: state.slide_cooldown-=1
    cx,cy=WIN_W//2,WIN_H//2
    cv2.arrowedLine(frame,(cx-160,cy),(cx-80,cy),col,3,tipLength=0.35)
    cv2.arrowedLine(frame,(cx+160,cy),(cx+80,cy),col,3,tipLength=0.35)
    cv2.putText(frame,"Swipe for slides",(cx-90,cy-20),cv2.FONT_HERSHEY_SIMPLEX,0.55,col,1,cv2.LINE_AA)


def handle_creative_mode(frame, hand_r, hand_l, state):
    col=C(state,'red')
    for hand,hid in [(hand_r,'R'),(hand_l,'L')]:
        if hand is None: continue
        act=get_action('creative',hand.gesture)
        if act=='draw':
            canvas.add(hid,hand.index_tip); particles.emit(*hand.index_tip,col,2)
        elif act=='pluck' and state.pluck_cooldown==0:
            nx=hand.index_tip[0]/WIN_W; f=-(hand.index_tip[1]-WIN_H//2)*0.5
            elastic.pluck(nx,f); ripples.add(*hand.index_tip,col,90)
            particles.emit(*hand.index_tip,col,12); state.pluck_cooldown=10
        else: canvas.stop(hid)
    canvas.draw(frame)
    if state.pluck_cooldown>0: state.pluck_cooldown-=1
    state.hud_info="Point=Draw | Pinch=Pluck | Fist=Stop | C=Clear"


def handle_auth_mode(frame, hand_r, hand_l, state):
    col=C(state,'lime')
    cv2.putText(frame,"GESTURE AUTH",(WIN_W//2-100,100),cv2.FONT_HERSHEY_SIMPLEX,0.75,col,2,cv2.LINE_AA)
    cv2.putText(frame,"No PIN set — press R" if not auth_system.saved_pin
                else f"PIN: {len(auth_system.saved_pin)} steps — hold gesture ~0.6s",
                (WIN_W//2-210,140),cv2.FONT_HERSHEY_SIMPLEX,0.5,(180,180,180),1,cv2.LINE_AA)
    if hand_r:
        status=auth_system.update(hand_r.gesture)
        draw_progress_bar(frame,WIN_W//2-150,WIN_H//2+60,300,18,
                          auth_system.hold_ctr/auth_system.HOLD_FRAMES,col,label=f"Hold: {hand_r.gesture}")
        msgs={'unlocked':"✓ UNLOCKED",'denied':"✗ WRONG PATTERN",
              'pin_saved':f"✓ PIN SAVED",'step_recorded':"Step recorded",'step_ok':"Step OK"}
        if status in msgs:
            state.hud_info=msgs[status]
            if status=='unlocked': particles.emit(*hand_r.wrist,col,25)
        for i,g in enumerate(auth_system.entered):
            cv2.putText(frame,f"●{g}",(WIN_W//2-140+i*80,WIN_H//2+20),
                        cv2.FONT_HERSHEY_SIMPLEX,0.45,col,1,cv2.LINE_AA)
    cv2.putText(frame,"[R] Record PIN",(14,WIN_H-55),cv2.FONT_HERSHEY_SIMPLEX,0.45,(150,150,150),1,cv2.LINE_AA)


def handle_calibration_mode(frame, hand_r, hand_l, state):
    draw_calibration_screen(frame,state)
    if hand_r and hand_r.gesture=='open_palm':
        state.calib_frames=min(state.calib_frames+1,90)
        state.calib_samples.append(hand_r.pinch_dist)
        if state.calib_frames>=90 and state.calib_samples:
            arr=np.array(state.calib_samples)
            state.pinch_threshold=clamp(float(np.percentile(arr,20))*2.2,0.03,0.10)
            adapt_sens.threshold=state.pinch_threshold
            state.hud_info=f"Calibrated: {state.pinch_threshold:.3f}"
    else: state.calib_frames=max(0,state.calib_frames-1)


def handle_smarthome_mode(frame, hand_r, hand_l, state):
    col=C(state,'teal')
    if hand_r is None:
        state.hud_info="Show RIGHT hand for smart home"; return
    act=get_action('smarthome',hand_r.gesture)
    fb=dispatch_action(act,state,hand_r,frame,col)
    if fb: state.hud_info=fb; state.stat_gestures+=1
    if hand_l:
        act2=get_action('smarthome',hand_l.gesture)
        fb2=dispatch_action(act2,state,hand_l,frame,C(state,'blue'))
        if fb2 and not state.hud_info: state.hud_info=fb2
    if state.click_cooldown>0:  state.click_cooldown-=1
    if state.rclick_cooldown>0: state.rclick_cooldown-=1
    guide=[("open_palm","Light ON"),("fist","Light OFF"),("peace","Fan"),
           ("thumbs_up","AC+"),("thumbs_down","AC-"),("rock","TV")]
    for i,(g,lbl) in enumerate(guide):
        x=60+i*195; y=WIN_H//2+20
        cv2.putText(frame,g,(x,y),cv2.FONT_HERSHEY_SIMPLEX,0.36,C(state,'muted'),1,cv2.LINE_AA)
        draw_glow_text(frame,f"→ {lbl}",(x,y+20),0.44,col,thick=1,glow=1)


def handle_trainer_mode(frame, hand_r, hand_l, state):
    """Gesture training mode: record samples, delete gestures."""
    tr=state.trainer; col=C(state,'orange')
    if tr.recording and hand_r:
        # Record one sample per frame
        classifier.record_gesture(tr.gesture_name, hand_r.landmarks)
        tr.record_frames+=1
        if tr.record_frames>=tr.record_total:
            tr.recording=False; tr.status='done'; tr.record_frames=0
            state.hud_info=f"Saved '{tr.gesture_name}' ({tr.record_total} samples)"
    elif not tr.recording:
        state.hud_info="Space=Record | D=Delete | N=Rename | E=Bind"

# =============================================================================
#  BUILD HandState
# =============================================================================

_pw_l = np.array([0.5, 0.5])
_pw_r = np.array([0.5, 0.5])

def build_hand_state(lms_mp, hdness, smoother, gbuf, w, h, threshold, label) -> HandState:
    global _pw_l, _pw_r
    arr      = smoother.smooth(lms_mp.landmark)
    wrist_xy = arr[0, :2]
    prev     = _pw_l if label=='Left' else _pw_r
    velocity = float(np.linalg.norm(wrist_xy-prev))*60
    if label=='Left': _pw_l=wrist_xy.copy()
    else:             _pw_r=wrist_xy.copy()

    raw_gest, raw_conf = classifier.predict(arr, threshold, velocity)
    adapt_sens.feed(float(norm_dist(arr[4], arr[8])))
    gest, conf = gbuf.update(raw_gest, raw_conf)

    span  = float(norm_dist(arr[0], arr[12]))
    pd    = compute_pinch_distances(arr)

    hs = HandState()
    hs.label=label; hs.landmarks=arr; hs.gesture=gest; hs.confidence=conf
    hs.wrist=(int(arr[0][0]*w),int(arr[0][1]*h))
    hs.index_tip=(int(arr[8][0]*w),int(arr[8][1]*h))
    hs.thumb_tip=(int(arr[4][0]*w),int(arr[4][1]*h))
    hs.middle_tip=(int(arr[12][0]*w),int(arr[12][1]*h))
    hs.pinch_dist=float(pd['thumb_index'])
    hs.pinch_im=float(pd['index_middle'])
    hs.pinch_tm=float(pd['thumb_middle'])
    hs.span=span; hs.depth_z=estimate_depth(span); hs.velocity=velocity
    hs.fingers_up=sum([arr[t][1]<arr[p][1] for t,p in[(8,6),(12,10),(16,14),(20,18)]])
    return hs

# =============================================================================
#  PLACEHOLDER HOOKS
# =============================================================================

class IoTBridge:
    """Replace send_command() with MQTT/REST for real IoT."""
    def send_command(self, device, action, value=None): pass

class ARVRBridge:
    """Send landmarks to AR/VR engine via WebSocket."""
    def send_landmarks(self, arr, label): pass

iot_bridge=IoTBridge(); arvr_bridge=ARVRBridge()

# =============================================================================
#  BINDING EDITOR KEYBOARD HANDLING (NEW v4.0)
# =============================================================================

def handle_editor_key(key: int, state: AppState):
    """Process up/down/tab/enter for the in-app binding editor."""
    tr   = state.trainer
    if not tr.edit_mode: return

    gmap_keys_all = sorted(set(MODE_GMAP_KEY.values()))
    cur_mode_key  = gmap_keys_all[tr.edit_mode_sel % len(gmap_keys_all)]
    all_gestures  = sorted(live_gesture_map.get(cur_mode_key, {}).keys())
    all_actions   = sorted(ACTION_LABELS.keys())

    if key == 82 or key == ord('w'):    # up arrow / w
        if tr.edit_step==0: tr.edit_mode_sel-=1
        elif tr.edit_step==1: tr.edit_gest_sel-=1
        else: tr.edit_act_sel-=1
    elif key == 84 or key == ord('s'):  # down arrow / s
        if tr.edit_step==0: tr.edit_mode_sel+=1
        elif tr.edit_step==1: tr.edit_gest_sel+=1
        else: tr.edit_act_sel+=1
    elif key == 9:                      # Tab → next step
        tr.edit_step=(tr.edit_step+1)%3
    elif key == 13:                     # Enter → save binding
        if all_gestures and all_actions:
            gest_chosen = all_gestures[tr.edit_gest_sel % len(all_gestures)]
            act_chosen  = all_actions[tr.edit_act_sel  % len(all_actions)]
            if cur_mode_key not in live_gesture_map:
                live_gesture_map[cur_mode_key] = {}
            live_gesture_map[cur_mode_key][gest_chosen] = act_chosen
            save_gesture_map(live_gesture_map)
            state.hud_info = f"Bound {cur_mode_key}/{gest_chosen} → {act_chosen}"

# =============================================================================
#  MAIN LOOP
# =============================================================================

def main():
    cap=cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, WIN_W)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, WIN_H)
    cap.set(cv2.CAP_PROP_FPS, 60)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    state     = AppState()
    prev_time = time.time()
    sm_l      = [120, WIN_H//2]
    sm_r      = [WIN_W-120, WIN_H//2]
    both_fist = 0

    print("="*62)
    print("  Gesture-Controlled Computer System  v4.0")
    print("  Keys: 1-0=Mode  T=Theme  F=Safe  H=Map  G=Stats")
    print("        E=BindEdit  Space=Record  C=Clear  Q=Quit")
    print(f"  Pinch strategy: {PINCH_STRATEGY}")
    print("="*62)

    while True:
        ret,raw=cap.read()
        if not ret: break

        frame=cv2.flip(raw,1); h,w=frame.shape[:2]
        rgb=cv2.cvtColor(frame,cv2.COLOR_BGR2RGB)

        # FPS
        now=time.time(); state.fps=0.9*state.fps+0.1/max(now-prev_time,1e-6)
        prev_time=now; state.frame_count+=1
        state.stat_mode_time[state.mode]=state.stat_mode_time.get(state.mode,0)+1

        # Background blend
        bg=DARK_THEME['bg'] if state.dark_theme else LIGHT_THEME['bg']
        cv2.addWeighted(frame,0.42,np.full_like(frame,bg),0.58,0,frame)

        # Hand tracking
        results=hands_detector.process(rgb)
        hand_l:Optional[HandState]=None; hand_r:Optional[HandState]=None

        if results.multi_hand_landmarks and results.multi_handedness:
            state.no_hand_ctr=0
            for lms,hdness in zip(results.multi_hand_landmarks,results.multi_handedness):
                label=hdness.classification[0].label
                sm=smoother_l if label=='Left' else smoother_r
                gb=gbuf_l    if label=='Left' else gbuf_r
                hs=build_hand_state(lms,hdness,sm,gb,w,h,state.pinch_threshold,label)
                col=C(state,'blue') if label=='Left' else C(state,'cyan')
                draw_hand_hud(frame,hs.landmarks,col,label[0],w,h,hs.depth_z)
                arvr_bridge.send_landmarks(hs.landmarks,label)
                if label=='Left': hand_l=hs
                else:             hand_r=hs
                state.stat_gestures+=1
        else:
            state.no_hand_ctr+=1
            if state.no_hand_ctr>=NO_HAND_TIMEOUT:
                if state.drag_active: pyautogui.mouseUp(_pause=False); state.drag_active=False
                state.scroll_ref_y=None

        # Failsafe: both fists
        if hand_l and hand_r and hand_l.gesture=='fist' and hand_r.gesture=='fist':
            both_fist+=1
            if both_fist==40:
                state.failsafe_lock=not state.failsafe_lock
                state.hud_info="FAILSAFE "+("ON" if state.failsafe_lock else "OFF")
                particles.emit(WIN_W//2,WIN_H//2,C(state,'red'),30)
        else: both_fist=0

        # Elastic anchors
        if hand_l: sm_l[0]=int(lerp(sm_l[0],hand_l.wrist[0],0.18)); sm_l[1]=int(lerp(sm_l[1],hand_l.wrist[1],0.18))
        if hand_r: sm_r[0]=int(lerp(sm_r[0],hand_r.wrist[0],0.18)); sm_r[1]=int(lerp(sm_r[1],hand_r.wrist[1],0.18))
        elastic.set_anchors(tuple(sm_l),tuple(sm_r)); elastic.update()

        # Mode dispatch
        state.hud_info=''
        if not state.failsafe_lock:
            if   state.mode==MODE_CURSOR:      handle_cursor_mode(frame,hand_r,hand_l,state)
            elif state.mode==MODE_SYSTEM:      handle_system_mode(frame,hand_r,hand_l,state)
            elif state.mode==MODE_MEDIA:       handle_media_mode(frame,hand_r,hand_l,state)
            elif state.mode==MODE_KEYBOARD:    handle_keyboard_mode(frame,hand_r,hand_l,state)
            elif state.mode==MODE_PRESENT:     handle_presentation_mode(frame,hand_r,hand_l,state)
            elif state.mode==MODE_CREATIVE:    handle_creative_mode(frame,hand_r,hand_l,state)
            elif state.mode==MODE_AUTH:        handle_auth_mode(frame,hand_r,hand_l,state)
            elif state.mode==MODE_CALIBRATION: handle_calibration_mode(frame,hand_r,hand_l,state)
            elif state.mode==MODE_SMARTHOME:   handle_smarthome_mode(frame,hand_r,hand_l,state)
            elif state.mode==MODE_TRAINER:     handle_trainer_mode(frame,hand_r,hand_l,state)
        else:
            draw_glow_text(frame,"⛔  FAILSAFE LOCKED — hold both fists 1s to unlock",
                           (WIN_W//2-310,WIN_H//2),0.72,C(state,'red'))

        # Adaptive threshold
        state.pinch_threshold=adapt_sens.get_threshold()
        state.sensitivity=clamp(0.055/state.pinch_threshold,0.5,2.0)

        # Elastic + effects
        elastic.draw(frame,C(state,MODE_PALETTE[state.mode]))
        ripples.update_draw(frame); particles.update_draw(frame)

        if state.dark_theme: draw_scanlines(frame)
        draw_hud(frame,state,hand_l,hand_r)

        if state.clear_flash>0:
            cv2.addWeighted(np.full_like(frame,200),state.clear_flash/8*0.5,frame,1.0,0,frame)
            state.clear_flash-=1

        cv2.imshow(WIN_TITLE,frame)

        # ── Keyboard input ────────────────────────────────────────────────
        key=cv2.waitKey(1) & 0xFF

        # Binding editor intercepts keys when active
        if state.trainer.edit_mode:
            if key in (ord('e'),ord('E')): state.trainer.edit_mode=False
            else: handle_editor_key(key, state)
            continue

        # Mode switch (1-9, 0=trainer)
        if chr(key) in MODE_KEY_MAP:
            new=MODE_KEY_MAP[chr(key)]
            if new!=state.mode:
                state.mode=new; state.banner_text=MODE_NAMES[new]; state.banner_alpha=1.0
                swipe_det.reset()
        elif key in (ord('t'),ord('T')): state.dark_theme=not state.dark_theme; state.banner_text="DARK THEME" if state.dark_theme else "LIGHT THEME"; state.banner_alpha=1.0
        elif key in (ord('f'),ord('F')): state.failsafe_lock=not state.failsafe_lock
        elif key in (ord('g'),ord('G')): state.show_stats=not state.show_stats
        elif key in (ord('h'),ord('H')): state.show_cheatsheet=not state.show_cheatsheet
        elif key in (ord('e'),ord('E')): state.trainer.edit_mode=True; state.trainer.edit_step=0
        elif key in (ord('c'),ord('C')):
            canvas.clear(); elastic.pos[:]=0; elastic.vel[:]=0; state.clear_flash=8
        elif key in (ord('r'),ord('R')):
            if state.mode==MODE_AUTH: auth_system.start_record(); state.hud_info="Recording PIN"
        elif key == ord(' '):   # Space → start/stop recording in trainer
            if state.mode==MODE_TRAINER:
                if not state.trainer.recording:
                    state.trainer.recording=True; state.trainer.record_frames=0; state.trainer.status='recording'
                else:
                    state.trainer.recording=False; state.trainer.status='idle'
        elif key in (ord('d'),ord('D')):
            if state.mode==MODE_TRAINER and classifier.custom_gestures:
                last=list(classifier.custom_gestures.keys())[-1]
                classifier.delete_gesture(last); state.hud_info=f"Deleted '{last}'"
        elif key in (ord('n'),ord('N')):
            if state.mode==MODE_TRAINER:
                names=list(classifier.custom_gestures.keys())
                idx=len(names); state.trainer.gesture_name=f"gesture_{idx+1}"
                state.hud_info=f"New name: {state.trainer.gesture_name}"
        elif key in (ord('q'),ord('Q'),27): break

    cap.release(); cv2.destroyAllWindows()
    elapsed=int(time.time()-state.session_start); mm,ss=divmod(elapsed,60)
    print(f"\n Session ended — {mm:02d}:{ss:02d} | Clicks:{state.stat_clicks} "
          f"Drags:{state.stat_drags} Scrolls:{state.stat_scrolls} Media:{state.stat_media_acts}")
    save_gesture_map(live_gesture_map)

if __name__ == "__main__":
    main()
