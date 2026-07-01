from flask import Flask, render_template, Response, request, redirect, url_for, session, jsonify
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python
from mediapipe.tasks.python import vision
import urllib.request
import os
import time
import math
import json
from datetime import datetime, timedelta

app = Flask(__name__)
app.secret_key = 'cheie_secreta_licenta_super_sigura'

# ==========================================
# 1. BAZA DE DATE LOCALĂ (SQLite) - ACTUALIZATĂ CU TABELĂ NOUĂ
# ==========================================
def init_db():
    conn = sqlite3.connect('utilizatori.db')
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  nickname TEXT UNIQUE NOT NULL,
                  password TEXT NOT NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS antrenamente
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_id INTEGER NOT NULL,
                  exercitiu TEXT NOT NULL,
                  seturi INTEGER NOT NULL,
                  repetari INTEGER NOT NULL,
                  data TIMESTAMP DEFAULT (datetime('now','localtime')),
                  FOREIGN KEY(user_id) REFERENCES users(id))''')
    
    # NOUA TABELA PENTRU EVOLUTIA POSTURALA
    c.execute('''CREATE TABLE IF NOT EXISTS scanari_posturale
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_id INTEGER NOT NULL,
                  umeri_diff REAL NOT NULL,
                  bazin_diff REAL NOT NULL,
                  data TIMESTAMP DEFAULT (datetime('now','localtime')),
                  FOREIGN KEY(user_id) REFERENCES users(id))''')
    
    conn.commit()
    conn.close()

init_db()

def bgr_to_hex(bgr_tuple):
    return "#{:02x}{:02x}{:02x}".format(bgr_tuple[2], bgr_tuple[1], bgr_tuple[0])

# ==========================================
# 2. VARIABILE GLOBALE PENTRU ANTRENAMENT & AI
# ==========================================
tip_exercitiu = ""
target_seturi = 0
target_repetari = 0
target_repetari_initial = 0 
stare_program = "PREGATIRE"
timp_start_cronometru = 0
set_curent = 1
repetari_curente = 0
stare_miscare = "Sus"
faza_corecta = False
salvat_in_db = False 
current_user_id = None 

timpi_reps = []             
start_rep_timp = 0          
rep_cu_eroare = False       
erori_pe_set = 0            
durata_pauza = 60           
total_timp_plank = 0        

feedback = "Gata de început!"
culoare_text = (255, 255, 255)
culoare_text_hex = "#ffffff"
mesaj_ai = ""               

# --- VARIABILE PENTRU SCANARE POSTURALĂ ---
stare_scanare = "PREGATIRE" 
timp_start_scanare = 0
date_scanare_colectate = []
rezultat_final_scanare = {}
salvat_scanare_in_db = False # Variabila noua pentru a preveni salvarile duble

# ==========================================
# 3. CONFIGURARE MEDIAPIPE & FUNCTII DESENARE
# ==========================================
def calculeaza_unghi(a, b, c):
    radians = math.atan2(c[1] - b[1], c[0] - b[0]) - math.atan2(a[1] - b[1], a[0] - b[0])
    angle = abs(radians * 180.0 / math.pi)
    if angle > 180.0: angle = 360 - angle
    return angle

def draw_text_with_border(img, text, pos, font, scale, color, thickness):
    cv2.putText(img, text, pos, font, scale, (0, 0, 0), thickness + 4, cv2.LINE_AA)
    cv2.putText(img, text, pos, font, scale, color, thickness, cv2.LINE_AA)

model_path = 'pose_landmarker_lite.task'
if not os.path.exists(model_path):
    urllib.request.urlretrieve("https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task", model_path)

base_options = python.BaseOptions(model_asset_path=model_path)
options = vision.PoseLandmarkerOptions(base_options=base_options, running_mode=vision.RunningMode.VIDEO)
detector = vision.PoseLandmarker.create_from_options(options)

CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 7), (0, 4), (4, 5), (5, 6), (6, 8), (9, 10),
    (11, 12), (11, 13), (13, 15), (15, 17), (15, 19), (15, 21), (17, 19),
    (12, 14), (14, 16), (16, 18), (16, 20), (16, 22), (18, 20), (11, 23),
    (12, 24), (23, 24), (23, 25), (24, 26), (25, 27), (26, 28), (27, 29),
    (28, 30), (29, 31), (30, 32), (27, 31), (28, 32)
]

# ==========================================
# 4. RUTE CONT (LOGIN / REGISTER)
# ==========================================
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        nickname = request.form['nickname']
        parola1 = request.form['parola1']
        parola2 = request.form['parola2']

        if parola1 != parola2:
            return render_template('register.html', eroare="Parolele nu sunt identice!")

        conn = sqlite3.connect('utilizatori.db')
        c = conn.cursor()
        try:
            hash_parola = generate_password_hash(parola1, method='pbkdf2:sha256')
            c.execute("INSERT INTO users (nickname, password) VALUES (?, ?)", (nickname, hash_parola))
            conn.commit()
        except sqlite3.IntegrityError:
            return render_template('register.html', eroare="Nickname deja folosit!")
        finally:
            conn.close()
        return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        nickname = request.form['nickname']
        parola = request.form['parola']

        conn = sqlite3.connect('utilizatori.db')
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE nickname = ?", (nickname,))
        user = c.fetchone()
        conn.close()

        if user and check_password_hash(user[2], parola):
            session['user'] = user[1]
            session['user_id'] = user[0]
            return redirect(url_for('index'))
        else:
            return render_template('login.html', eroare="Nickname sau parolă incorecte!")
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('user', None)
    session.pop('user_id', None)
    return redirect(url_for('login'))

# ==========================================
# 5. RUTE APLICAȚIE PRINCIPALĂ ȘI ISTORIC
# ==========================================
@app.route('/')
def index():
    if 'user' not in session: return redirect(url_for('login'))
    return render_template('meniu.html', utilizator=session['user'])

@app.route('/istoric')
def istoric():
    if 'user' not in session: return redirect(url_for('login'))
    
    user_id = session['user_id']
    conn = sqlite3.connect('utilizatori.db')
    c = conn.cursor()
    c.execute("SELECT exercitiu, seturi, repetari, data FROM antrenamente WHERE user_id = ? ORDER BY data ASC", (user_id,))
    rows = c.fetchall()
    conn.close()

    antrenamente_grupate = []
    antrenament_curent = None
    ultimul_total = {} 
    date_chart = {
        'Flotari': {'labels': [], 'data': []},
        'Genoflexiuni': {'labels': [], 'data': []},
        'Jumping Jacks': {'labels': [], 'data': []},
        'Plank': {'labels': [], 'data': []}
    }

    for row in rows:
        exercitiu, seturi, repetari, data_str = row
        data_obj = datetime.strptime(data_str, '%Y-%m-%d %H:%M:%S')
        total_curent = seturi * repetari
        
        progres = total_curent - ultimul_total.get(exercitiu, total_curent)
        ultimul_total[exercitiu] = total_curent
        
        if exercitiu in date_chart:
            date_chart[exercitiu]['labels'].append(data_obj.strftime('%d %b'))
            date_chart[exercitiu]['data'].append(total_curent)

        if antrenament_curent is None:
            antrenament_curent = {'start': data_obj, 'end': data_obj, 'exercitii': []}
        else:
            timp_trecut = data_obj - antrenament_curent['end']
            if timp_trecut > timedelta(hours=2):
                antrenamente_grupate.append(antrenament_curent)
                antrenament_curent = {'start': data_obj, 'end': data_obj, 'exercitii': []}
            else:
                antrenament_curent['end'] = data_obj
        
        antrenament_curent['exercitii'].append({
            'nume': exercitiu,
            'seturi': seturi,
            'repetari': repetari,
            'total': total_curent,
            'progres': progres
        })
        
    if antrenament_curent:
        antrenamente_grupate.append(antrenament_curent)

    istoric_tabel = []
    for i, antr in enumerate(antrenamente_grupate):
        durata_secunde = (antr['end'] - antr['start']).total_seconds()
        durata_str = "< 5 min" if durata_secunde == 0 else f"~ {int(durata_secunde // 60) + 5} min"
            
        istoric_tabel.append({
            'nr': i + 1,
            'data_afisare': antr['start'].strftime('%d %b %Y, %H:%M'),
            'durata': durata_str,
            'exercitii': antr['exercitii']
        })

    istoric_tabel.reverse() 
    return render_template('istoric.html', istoric=istoric_tabel, date_chart=json.dumps(date_chart))

@app.route('/get_workout_data')
def get_workout_data():
    return jsonify({
        'set_curent': set_curent,
        'target_seturi': target_seturi,
        'repetari_curente': repetari_curente,
        'target_repetari': target_repetari,
        'feedback': feedback,
        'culoare_text_hex': culoare_text_hex,
        'mesaj_ai': mesaj_ai
    })

@app.route('/start', methods=['POST'])
def start():
    if 'user' not in session: return redirect(url_for('login'))

    global tip_exercitiu, target_seturi, target_repetari, target_repetari_initial, stare_program, timp_start_cronometru, set_curent, repetari_curente, stare_miscare, salvat_in_db, current_user_id
    global timpi_reps, erori_pe_set, rep_cu_eroare, durata_pauza, mesaj_ai, total_timp_plank
    global feedback, culoare_text, culoare_text_hex
    
    current_user_id = session['user_id']
    tip_exercitiu = request.form.get('exercitiu')
    target_seturi = int(request.form.get('seturi'))
    target_repetari = int(request.form.get('repetari'))
    target_repetari_initial = target_repetari 
    
    stare_program = "PREGATIRE"
    timp_start_cronometru = time.time()
    set_curent = 1
    repetari_curente = 0
    total_timp_plank = 0
    
    stare_miscare = "Jos" if tip_exercitiu == "Jumping Jacks" else "Asteptare" if tip_exercitiu == "Plank" else "Sus"
    salvat_in_db = False 
    
    timpi_reps = []
    erori_pe_set = 0
    rep_cu_eroare = False
    durata_pauza = 60
    mesaj_ai = ""
    
    feedback = "Aseaza-te in pozitie de start!"
    culoare_text = (255, 255, 255)
    culoare_text_hex = "#ffffff"
    
    return render_template('camera.html', exercitiu=tip_exercitiu)

# ==========================================
# 6. RUTE NOI: SCANARE POSTURALĂ AI & EVOLUȚIE
# ==========================================
@app.route('/scanare_info')
def scanare_info():
    if 'user' not in session: return redirect(url_for('login'))
    return render_template('scanare_info.html')

@app.route('/start_scanare')
def start_scanare():
    if 'user' not in session: return redirect(url_for('login'))
    global stare_scanare, timp_start_scanare, date_scanare_colectate, salvat_scanare_in_db, current_user_id
    
    current_user_id = session['user_id']
    stare_scanare = "PREGATIRE"
    timp_start_scanare = time.time()
    date_scanare_colectate = []
    salvat_scanare_in_db = False
    
    return render_template('scanare.html')

@app.route('/status_scanare')
def status_scanare():
    global stare_scanare
    timp_ramas = 0
    if stare_scanare == "PREGATIRE":
        timp_ramas = 10 - int(time.time() - timp_start_scanare)
        mesaj = f"Așează-te la 2 metri distanță! Scanarea începe în {timp_ramas}..."
    elif stare_scanare == "SCANARE":
        mesaj = "Te scanez... Stai perfect nemișcat!"
    else:
        mesaj = "Scanare completă! Generăm raportul..."
    
    return jsonify({'mesaj': mesaj, 'finalizat': stare_scanare == "FINAL"})

@app.route('/rezultat_scanare')
def rezultat_scanare():
    global rezultat_final_scanare
    if 'user' not in session: return redirect(url_for('login'))
    
    dif_tot = rezultat_final_scanare.get('umeri_diff', 0) + rezultat_final_scanare.get('bazin_diff', 0) + rezultat_final_scanare.get('cap_diff', 0)
    
    if dif_tot < 2.5:
        msg = "Postura ta este excelentă! Ai o simetrie foarte bună a corpului."
        cls = "ok"
    elif dif_tot < 6.0:
        msg = "Nu este chiar așa de rău. Totul se poate remedia în timp cu ajutorul exercițiilor recomandate mai jos."
        cls = "mediu"
    else:
        msg = "Se pare că postura ta prezintă asimetrii pronunțate. Recomandăm exercițiile de mai jos și consultarea unui specialist dacă simți dureri."
        cls = "grav"

    return render_template('rezultat_scanare.html', date=rezultat_final_scanare, mesaj_principal=msg, clasa_severitate=cls)

# RUTA NOUA: PENTRU AFISAREA GRAFICULUI DE EVOLUTIE
@app.route('/evolutie_postura')
def evolutie_postura():
    if 'user' not in session: return redirect(url_for('login'))
    
    conn = sqlite3.connect('utilizatori.db')
    c = conn.cursor()
    c.execute("SELECT umeri_diff, bazin_diff, data FROM scanari_posturale WHERE user_id = ? ORDER BY data ASC", (session['user_id'],))
    rows = c.fetchall()
    conn.close()

    labels = []
    data_umeri = []
    data_bazin = []
    
    for row in rows:
        data_obj = datetime.strptime(row[2], '%Y-%m-%d %H:%M:%S')
        labels.append(data_obj.strftime('%d %b')) # Afisam doar Ziua si Luna
        data_umeri.append(row[0])
        data_bazin.append(row[1])

    chart_data = {'labels': labels, 'umeri': data_umeri, 'bazin': data_bazin}
    
    return render_template('evolutie_postura.html', chart_data=json.dumps(chart_data))

def gen_scan_frames():
    global stare_scanare, timp_start_scanare, date_scanare_colectate, rezultat_final_scanare, salvat_scanare_in_db, current_user_id
    
    cap = cv2.VideoCapture(0, cv2.CAP_AVFOUNDATION)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)

    while True:
        success, frame = cap.read()
        if not success: break
        
        h, w, _ = frame.shape
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)
        timestamp_ms = int(time.time() * 1000)

        pose_result = detector.detect_for_video(mp_image, timestamp_ms)

        if pose_result.pose_landmarks:
            landmarks = pose_result.pose_landmarks[0]
            points = [(int(l.x * w), int(l.y * h)) for l in landmarks]
            
            for p1, p2 in CONNECTIONS:
                if p1 < len(points) and p2 < len(points):
                    cv2.line(frame, points[p1], points[p2], (255, 0, 0), 2)
            for pt in points:
                cv2.circle(frame, pt, 5, (0, 255, 0), -1)

            if stare_scanare == "SCANARE":
                 try:
                     # Extragere puncte pentru Gat/Cap (Ochi stang si Ochi drept)
                     y_stg_ochi = points[2][1]
                     y_dr_ochi = points[5][1]
                     
                     y_stg_umar = points[11][1]
                     y_dr_umar = points[12][1]
                     y_stg_bazin = points[23][1]
                     y_dr_bazin = points[24][1]
                     
                     cm_per_pixel = 0.15 
                     gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                     _, thresh = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY)
                     contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                     for cnt in contours:
                         area = cv2.contourArea(cnt)
                         if area > 5000:
                             x_r, y_r, w_r, h_r = cv2.boundingRect(cnt)
                             aspect_ratio = float(w_r)/h_r
                             if 1.3 < aspect_ratio < 1.5: 
                                 cm_per_pixel = 29.7 / w_r
                                 cv2.rectangle(frame, (x_r, y_r), (x_r+w_r, y_r+h_r), (0, 255, 255), 3)
                                 break

                     date_scanare_colectate.append({
                         'cap_diff_px': abs(y_stg_ochi - y_dr_ochi), # NOU: Asimetria capului
                         'umar_diff_px': abs(y_stg_umar - y_dr_umar),
                         'bazin_diff_px': abs(y_stg_bazin - y_dr_bazin),
                         'cm_ratio': cm_per_pixel
                     })
                 except IndexError: pass

        if stare_scanare == "PREGATIRE":
            timp_ramas = 10 - int(time.time() - timp_start_scanare)
            if timp_ramas > 0:
                draw_text_with_border(frame, f"{timp_ramas}s", (w//2 - 50, h//2), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 255, 255), 5)
            else:
                stare_scanare = "SCANARE"
                timp_start_scanare = time.time()
        
        elif stare_scanare == "SCANARE":
            timp_ramas = 3 - int(time.time() - timp_start_scanare)
            draw_text_with_border(frame, "SCANEZ...", (w//2 - 150, h//2), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 255), 4)
            if timp_ramas <= 0:
                stare_scanare = "FINAL"
                if len(date_scanare_colectate) > 0:
                    medie_cap_px = sum(d['cap_diff_px'] for d in date_scanare_colectate) / len(date_scanare_colectate)
                    medie_umar_px = sum(d['umar_diff_px'] for d in date_scanare_colectate) / len(date_scanare_colectate)
                    medie_bazin_px = sum(d['bazin_diff_px'] for d in date_scanare_colectate) / len(date_scanare_colectate)
                    medie_ratio = sum(d['cm_ratio'] for d in date_scanare_colectate) / len(date_scanare_colectate)
                    
                    rezultat_final_scanare = {
                        'cap_diff': round(medie_cap_px * medie_ratio, 1), # NOU: Trimitem catre front-end
                        'umeri_diff': round(medie_umar_px * medie_ratio, 1),
                        'bazin_diff': round(medie_bazin_px * medie_ratio, 1),
                        'cm_per_pixel': round(medie_ratio, 3),
                        'a4_status': "Detectată" if medie_ratio != 0.15 else "Estimată (Foaie nedetectată)"
                    }
                    
                    # SALVARE IN BAZA DE DATE
                    if not salvat_scanare_in_db and current_user_id is not None:
                        try:
                            conn = sqlite3.connect('utilizatori.db')
                            c = conn.cursor()
                            c.execute("INSERT INTO scanari_posturale (user_id, umeri_diff, bazin_diff) VALUES (?, ?, ?)", 
                                      (current_user_id, rezultat_final_scanare['umeri_diff'], rezultat_final_scanare['bazin_diff']))
                            conn.commit()
                            conn.close()
                        except Exception as e:
                            pass
                        salvat_scanare_in_db = True

                else:
                    rezultat_final_scanare = {'cap_diff': 0, 'umeri_diff': 0, 'bazin_diff': 0, 'cm_per_pixel': 0, 'a4_status': "Eroare"}

        ret, buffer = cv2.imencode('.jpg', frame)
        yield (b'--frame\r\n' b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')

@app.route('/scanare_feed')
def scanare_feed():
    return Response(gen_scan_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

# ==========================================
# 7. GENERATORUL VIDEO (CAMERA HD 16:9) PENTRU ANTRENAMENT
# ==========================================
def gen_frames():
    global stare_program, timp_start_cronometru, set_curent, repetari_curente, stare_miscare, faza_corecta, tip_exercitiu, salvat_in_db, current_user_id
    global timpi_reps, start_rep_timp, rep_cu_eroare, erori_pe_set, durata_pauza, mesaj_ai, target_repetari, target_repetari_initial, total_timp_plank
    global feedback, culoare_text, culoare_text_hex

    cap = cv2.VideoCapture(0, cv2.CAP_AVFOUNDATION)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    
    if tip_exercitiu == "Flotari": feedback = "Aseaza-te in pozitie de flotare!"
    elif tip_exercitiu == "Genoflexiuni": feedback = "Aseaza-te in pozitie de genoflexiuni!"
    elif tip_exercitiu == "Plank": feedback = "Aseaza-te pe coate! Cronometrul porneste automat."
    elif tip_exercitiu == "Fandari": feedback = "Stai drept, pregătit pentru fandare!"
    elif tip_exercitiu == "RidicariYT": feedback = "Stai drept, brațele pe lângă corp."
    # NOI: FEEDBACK PENTRU GÂT/UMERI
    elif tip_exercitiu == "Shrugs": feedback = "Stai drept, brațele relaxate pe lângă corp."
    elif tip_exercitiu == "NeckBends": feedback = "Stai drept. Apleacă ușor capul."
    else: feedback = "Stai in picioare, cu fata la camera!"
    
    culoare_text = (255, 255, 255)
    culoare_text_hex = bgr_to_hex(culoare_text)

    umar_y_start = 0
    directie_asteptata = "Stanga" # Variabila noua adaugata pentru alternarea NeckBends

    while True:
        success, frame = cap.read()
        if not success: break

        # Rasturnam imaginea pentru anumite exercitii
        if tip_exercitiu in ["Jumping Jacks", "RidicariYT", "Shrugs", "NeckBends"]: frame = cv2.flip(frame, 1)

        h, w, _ = frame.shape
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)
        timestamp_ms = int(time.time() * 1000)

        pose_result = detector.detect_for_video(mp_image, timestamp_ms)

        if pose_result.pose_landmarks and stare_program in ["PREGATIRE", "LUCRU"]:
            landmarks = pose_result.pose_landmarks[0]
            points = []
            for landmark in landmarks:
                x, y = int(landmark.x * w), int(landmark.y * h)
                points.append((x, y))
                cv2.circle(frame, (x, y), 5, (0, 255, 0), -1)

            for p1, p2 in CONNECTIONS:
                if p1 < len(points) and p2 < len(points):
                    cv2.line(frame, points[p1], points[p2], (255, 0, 0), 2)

            try:
                # Calculare Unghiuri
                if tip_exercitiu == "Flotari" or tip_exercitiu == "Plank":
                    unghi_1 = calculeaza_unghi(points[11], points[13], points[15]) 
                    unghi_2 = calculeaza_unghi(points[11], points[23], points[27]) 
                elif tip_exercitiu == "Genoflexiuni":
                    unghi_1 = calculeaza_unghi(points[23], points[25], points[27]) 
                    unghi_2 = calculeaza_unghi(points[11], points[23], points[25]) 
                elif tip_exercitiu == "Jumping Jacks":
                    unghi_brat_stg = calculeaza_unghi(points[23], points[11], points[15])
                    unghi_brat_dr = calculeaza_unghi(points[24], points[12], points[16])
                    unghi_1 = (unghi_brat_stg + unghi_brat_dr) / 2 
                    dist_glezne = math.hypot(points[27][0] - points[28][0], points[27][1] - points[28][1])
                    latime_umeri = math.hypot(points[11][0] - points[12][0], points[11][1] - points[12][1])
                    unghi_2 = dist_glezne / latime_umeri if latime_umeri > 0 else 0 
                elif tip_exercitiu == "Fandari":
                    unghi_g_stg = calculeaza_unghi(points[23], points[25], points[27])
                    unghi_g_dr = calculeaza_unghi(points[24], points[26], points[28])
                    unghi_1 = min(unghi_g_stg, unghi_g_dr) 
                elif tip_exercitiu == "RidicariYT":
                    # Unghi intre trunchi si brat
                    unghi_b_stg = calculeaza_unghi(points[23], points[11], points[13])
                    unghi_b_dr = calculeaza_unghi(points[24], points[12], points[14])
                    unghi_1 = (unghi_b_stg + unghi_b_dr) / 2
                
                # NOI: Calculare masuratori pentru noile exercitii de gat/postura
                elif tip_exercitiu == "Shrugs":
                    y_umar_curent = (points[11][1] + points[12][1]) / 2 
                    if stare_program == "PREGATIRE":
                        umar_y_start = y_umar_curent
                    unghi_1 = umar_y_start - y_umar_curent
                elif tip_exercitiu == "NeckBends":
                    # Masuram proportia distantei dintre nas (0) si umarul stang (11) fata de umarul drept (12)
                    dist_nas_stg = math.hypot(points[0][0] - points[11][0], points[0][1] - points[11][1])
                    dist_nas_dr = math.hypot(points[0][0] - points[12][0], points[0][1] - points[12][1])
                    unghi_1 = dist_nas_stg / (dist_nas_dr + 0.1) 

            except IndexError: pass 

        if stare_program == "PREGATIRE":
            timp_ramas = 10 - int(time.time() - timp_start_cronometru)
            if timp_ramas > 0:
                draw_text_with_border(frame, f"Incepem in {timp_ramas}", (w//2 - 150, h//2), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 165, 255), 4)
            else:
                stare_program = "LUCRU"
                start_rep_timp = time.time() 

        elif stare_program == "LUCRU":
            try:
                if tip_exercitiu == "Flotari":
                    if unghi_2 < 155:
                        feedback, culoare_text, rep_cu_eroare = "Eroare: Spatele drept!", (0, 0, 255), True
                        culoare_text_hex = bgr_to_hex(culoare_text)
                        faza_corecta = False
                    else:
                        if unghi_1 > 160:
                            stare_miscare, feedback, culoare_text = "Sus", "Coboara controlat...", (255, 255, 255)
                            culoare_text_hex = bgr_to_hex(culoare_text)
                            if faza_corecta: 
                                repetari_curente += 1
                                faza_corecta = False
                                timpi_reps.append(time.time() - start_rep_timp)
                                start_rep_timp = time.time()
                                if rep_cu_eroare: erori_pe_set += 1; rep_cu_eroare = False

                        elif 90 < unghi_1 <= 160 and stare_miscare == "Sus":
                            feedback, culoare_text = "Coboara mai mult!", (0, 255, 255)
                            culoare_text_hex = bgr_to_hex(culoare_text)
                        elif unghi_1 <= 90:
                            stare_miscare, faza_corecta, feedback, culoare_text = "Jos", True, "Perfect! Impinge sus.", (0, 255, 0)
                            culoare_text_hex = bgr_to_hex(culoare_text)

                elif tip_exercitiu == "Genoflexiuni":
                    if unghi_2 < 60:
                        feedback, culoare_text, rep_cu_eroare = "Eroare: Spatele prea aplecat!", (0, 0, 255), True
                        culoare_text_hex = bgr_to_hex(culoare_text)
                        faza_corecta = False
                    else:
                        if unghi_1 > 160:
                            stare_miscare, feedback, culoare_text = "Sus", "Coboara controlat...", (255, 255, 255)
                            culoare_text_hex = bgr_to_hex(culoare_text)
                            if faza_corecta: 
                                repetari_curente += 1
                                faza_corecta = False
                                timpi_reps.append(time.time() - start_rep_timp)
                                start_rep_timp = time.time()
                                if rep_cu_eroare: erori_pe_set += 1; rep_cu_eroare = False

                        elif 100 < unghi_1 <= 160 and stare_miscare == "Sus":
                            feedback, culoare_text = "Coboara mai mult!", (0, 255, 255)
                            culoare_text_hex = bgr_to_hex(culoare_text)
                        elif unghi_1 <= 100:
                            stare_miscare, faza_corecta, feedback, culoare_text = "Jos", True, "Perfect! Ridica-te.", (0, 255, 0)
                            culoare_text_hex = bgr_to_hex(culoare_text)

                elif tip_exercitiu == "Jumping Jacks":
                    if stare_miscare == "Jos":
                        if unghi_1 > 140 and unghi_2 > 1.4:
                            stare_miscare, faza_corecta, feedback, culoare_text = "Sus", True, "Perfect! Apropie.", (0, 255, 0)
                            culoare_text_hex = bgr_to_hex(culoare_text)
                        elif unghi_1 <= 140 or unghi_2 <= 1.4:
                            feedback, culoare_text = "Sari desfacand mainile si picioarele!", (255, 255, 255)
                            culoare_text_hex = bgr_to_hex(culoare_text)
                            rep_cu_eroare = True 
                    elif stare_miscare == "Sus":
                        if unghi_1 < 50 and unghi_2 < 1.1:
                            stare_miscare = "Jos"
                            if faza_corecta: 
                                repetari_curente += 1
                                faza_corecta = False
                                timpi_reps.append(time.time() - start_rep_timp)
                                start_rep_timp = time.time()
                                if rep_cu_eroare: erori_pe_set += 1; rep_cu_eroare = False
                                
                            feedback, culoare_text = "Excelent!", (0, 255, 0)
                            culoare_text_hex = bgr_to_hex(culoare_text)

                elif tip_exercitiu == "Fandari":
                    if unghi_1 > 160:
                        stare_miscare, feedback, culoare_text = "Sus", "Coboară genunchiul...", (255, 255, 255)
                        culoare_text_hex = bgr_to_hex(culoare_text)
                        if faza_corecta: 
                            repetari_curente += 1
                            faza_corecta = False
                            timpi_reps.append(time.time() - start_rep_timp)
                            start_rep_timp = time.time()
                    elif 100 < unghi_1 <= 160 and stare_miscare == "Sus":
                        feedback, culoare_text = "Mai jos!", (0, 255, 255)
                        culoare_text_hex = bgr_to_hex(culoare_text)
                    elif unghi_1 <= 100:
                        stare_miscare, faza_corecta, feedback, culoare_text = "Jos", True, "Perfect! Revino.", (0, 255, 0)
                        culoare_text_hex = bgr_to_hex(culoare_text)
                
                elif tip_exercitiu == "RidicariYT":
                    if unghi_1 < 40:
                        stare_miscare, feedback, culoare_text = "Jos", "Ridică brațele sus (Y)!", (255, 255, 255)
                        culoare_text_hex = bgr_to_hex(culoare_text)
                        if faza_corecta: 
                            repetari_curente += 1
                            faza_corecta = False
                            timpi_reps.append(time.time() - start_rep_timp)
                            start_rep_timp = time.time()
                    elif unghi_1 >= 130:
                        stare_miscare, faza_corecta, feedback, culoare_text = "Sus", True, "Perfect! Coboară încet.", (0, 255, 0)
                        culoare_text_hex = bgr_to_hex(culoare_text)

                elif tip_exercitiu == "Shrugs":
                    if unghi_1 > 25:
                        stare_miscare, faza_corecta, feedback, culoare_text = "Sus", True, "Perfect! Lasă umerii jos.", (0, 255, 0)
                        culoare_text_hex = bgr_to_hex(culoare_text)
                    elif unghi_1 < 10:
                        stare_miscare, feedback, culoare_text = "Jos", "Trage umerii în sus!", (255, 255, 255)
                        culoare_text_hex = bgr_to_hex(culoare_text)
                        if faza_corecta: 
                            repetari_curente += 1
                            faza_corecta = False
                            timpi_reps.append(time.time() - start_rep_timp)
                            start_rep_timp = time.time()

                # LOGICA NOUA NECKBENDS - Cu cerinta stanga/dreapta alternata (INVERSAT PENTRU EFECT DE OGLINDA)
                elif tip_exercitiu == "NeckBends":
                    if 0.85 < unghi_1 < 1.15:
                        stare_miscare = "Centru"
                        feedback = f"Apleacă capul spre {directie_asteptata.lower()}!"
                        culoare_text = (255, 255, 255)
                        culoare_text_hex = bgr_to_hex(culoare_text)
                        if faza_corecta: 
                            repetari_curente += 1
                            faza_corecta = False
                            directie_asteptata = "Dreapta" if directie_asteptata == "Stanga" else "Stanga"
                            timpi_reps.append(time.time() - start_rep_timp)
                            start_rep_timp = time.time()
                    elif unghi_1 <= 0.7 and directie_asteptata == "Dreapta":
                        stare_miscare, faza_corecta, feedback, culoare_text = "Aplecat", True, "Excelent! Revino.", (0, 255, 0)
                        culoare_text_hex = bgr_to_hex(culoare_text)
                    elif unghi_1 >= 1.3 and directie_asteptata == "Stanga":
                        stare_miscare, faza_corecta, feedback, culoare_text = "Aplecat", True, "Excelent! Revino.", (0, 255, 0)
                        culoare_text_hex = bgr_to_hex(culoare_text)
                    elif (unghi_1 <= 0.7 and directie_asteptata == "Stanga") or (unghi_1 >= 1.3 and directie_asteptata == "Dreapta"):
                        feedback = f"Greșit! Apleacă spre {directie_asteptata.lower()}."
                        culoare_text = (0, 0, 255)
                        culoare_text_hex = bgr_to_hex(culoare_text)

                elif tip_exercitiu == "Plank":
                    if unghi_2 > 155: 
                        if stare_miscare == "Asteptare":
                            stare_miscare = "In_curs"
                            start_rep_timp = time.time()
                            repetari_curente = 0
                        else:
                            repetari_curente = int(time.time() - start_rep_timp)
                        
                        feedback, culoare_text = "Mentine pozitia!", (0, 255, 0)
                        culoare_text_hex = bgr_to_hex(culoare_text)
                        timpi_reps.clear() 
                    else:
                        if stare_miscare == "In_curs":
                            feedback, culoare_text = "Te-ai oprit?", (0, 0, 255)
                            culoare_text_hex = bgr_to_hex(culoare_text)
                            
                            if len(timpi_reps) == 0:
                                timpi_reps.append(time.time())
                            elif time.time() - timpi_reps[0] > 3: 
                                total_timp_plank += repetari_curente
                                if set_curent < target_seturi:
                                    durata_pauza = 60
                                    mesaj_ai = f"Ai mentinut plank-ul {repetari_curente} secunde! Pauza de recuperare."
                                    stare_program = "PAUZA"
                                    timp_start_cronometru = time.time()
                                    stare_miscare = "Asteptare"
                                else:
                                    stare_program = "FINAL"
                        else:
                            feedback, culoare_text = "Aseaza-te pe coate cu spatele drept!", (255, 255, 255)
                            culoare_text_hex = bgr_to_hex(culoare_text)

                if tip_exercitiu != "Plank":
                    if repetari_curente >= target_repetari:
                        if set_curent < target_seturi:
                            oboseala_timp = False
                            if len(timpi_reps) >= 4:
                                media_primele = sum(timpi_reps[:2]) / 2
                                ultimele_doua = sum(timpi_reps[-2:]) / 2
                                if ultimele_doua > (media_primele * 1.5):
                                    oboseala_timp = True

                            if oboseala_timp or erori_pe_set >= 2:
                                durata_pauza = 90 
                                mesaj_ai = f"Detectata oboseala sau erori de executie. Am crescut pauza la {durata_pauza} sec pentru o recuperare optima."
                            else:
                                durata_pauza = 60
                                mesaj_ai = "Forma si ritm excelent! Mentinem pauza standard de 60 sec."

                            stare_program = "PAUZA"
                            timp_start_cronometru = time.time()
                        else:
                            stare_program = "FINAL"

            except NameError: pass

        elif stare_program == "PAUZA":
            timp_ramas = durata_pauza - int(time.time() - timp_start_cronometru)
            if timp_ramas > 0:
                draw_text_with_border(frame, "Pauza!", (w//2 - 100, h//2 - 40), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 255, 255), 4)
                draw_text_with_border(frame, f"Mai ai {timp_ramas} sec", (w//2 - 120, h//2 + 40), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 3)
            else:
                set_curent += 1; repetari_curente = 0; stare_program = "PREGATIRE" 
                timp_start_cronometru = time.time()
                timpi_reps = []
                erori_pe_set = 0

        elif stare_program == "FINAL":
            cv2.rectangle(frame, (0, 0), (w, h), (0, 100, 0), -1) 
            draw_text_with_border(frame, "Felicitari! Ai terminat!", (w//2 - 250, h//2), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 4)
            
            if not salvat_in_db and current_user_id is not None:
                try:
                    conn = sqlite3.connect('utilizatori.db')
                    c = conn.cursor()
                    
                    if tip_exercitiu == "Plank":
                        valoare_salvata = int(total_timp_plank / target_seturi) if target_seturi > 0 else 0
                    else:
                        valoare_salvata = target_repetari_initial

                    c.execute("INSERT INTO antrenamente (user_id, exercitiu, seturi, repetari) VALUES (?, ?, ?, ?)", 
                              (current_user_id, tip_exercitiu, target_seturi, valoare_salvata))
                    conn.commit()
                    conn.close()
                except Exception as e:
                    pass
                salvat_in_db = True

        ret, buffer = cv2.imencode('.jpg', frame)
        frame_bytes = buffer.tobytes()
        yield (b'--frame\r\n'
               b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')

@app.route('/video_feed')
def video_feed():
    return Response(gen_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

if __name__ == '__main__':
    app.run(debug=True, threaded=True)