from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.common.exceptions import TimeoutException, NoSuchElementException, WebDriverException
import time
import random
import os
import shutil
from datetime import datetime
import threading
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timedelta
import uuid
from collections import defaultdict
import gc

app = Flask(__name__, static_folder='.')
CORS(app)

# Sistema de sesiones por usuario (cada usuario tiene su propio estado)
user_sessions = {}
sessions_lock = threading.Lock()

# Límite de recursos
MAX_CONCURRENT_TESTS = 50  # Máximo de tests simultáneos
active_tests_count = 0
active_tests_lock = threading.Lock()

def get_or_create_session(session_id):
    """Obtiene o crea una sesión de usuario"""
    with sessions_lock:
        if session_id not in user_sessions:
            user_sessions[session_id] = {
                'running': False,
                'progress': 0,
                'total': 0,
                'current': '',
                'logs': [],
                'results': {'success': 0, 'failed': 0, 'valid_credentials': []},
                'last_heartbeat': None,
                'created_at': datetime.now()
            }
        return user_sessions[session_id]

def cleanup_old_sessions():
    """Limpia sesiones inactivas (más de 30 minutos)"""
    with sessions_lock:
        now = datetime.now()
        expired = [
            sid for sid, sess in user_sessions.items()
            if (now - sess.get('created_at', now)).total_seconds() > 1800
            and not sess.get('running', False)
        ]
        for sid in expired:
            del user_sessions[sid]
        if expired:
            gc.collect()  # Liberar memoria

def add_log(session_state, message, log_type='info'):
    """Añade log a una sesión específica"""
    timestamp = datetime.now().strftime("%H:%M:%S")
    session_state['logs'].append({
        'time': timestamp, 
        'message': message, 
        'type': log_type
    })
    # Limitar logs a 50 (antes era 100)
    if len(session_state['logs']) > 50:
        session_state['logs'].pop(0)

class SeleniumTester:
    def __init__(self, target_url, session_state, headless=True):
        self.driver = None
        self.target_url = target_url
        self.session_state = session_state
        self.headless = headless
        self.initial_url = None
        self.initial_path = None
        
    def setup_driver(self):
        """Configura Chrome con mínimo consumo de recursos"""
        add_log(self.session_state, "Iniciando navegador...", "info")
        
        options = Options()
        
        if self.headless:
            options.add_argument('--headless=new')
        
        # Opciones ULTRA optimizadas para bajo consumo
        options.add_argument('--no-sandbox')
        options.add_argument('--disable-dev-shm-usage')
        options.add_argument('--disable-gpu')
        options.add_argument('--disable-software-rasterizer')
        options.add_argument('--window-size=1280,720')  # Ventana más pequeña
        options.add_argument('--disable-blink-features=AutomationControlled')
        options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36')
        
        # NUEVAS optimizaciones críticas
        options.add_argument('--disable-images')  # No cargar imágenes
        options.add_argument('--disable-javascript')  # Desactivar JS innecesario (cuidado con SPAs)
        options.add_argument('--blink-settings=imagesEnabled=false')
        options.add_argument('--disable-plugins')
        options.add_argument('--disable-extensions')
        options.add_argument('--disable-popup-blocking')
        options.add_argument('--disable-notifications')
        options.add_argument('--disable-default-apps')
        options.add_argument('--no-first-run')
        options.add_argument('--no-default-browser-check')
        options.add_argument('--disable-hang-monitor')
        options.add_argument('--disable-prompt-on-repost')
        options.add_argument('--disable-sync')
        options.add_argument('--disable-translate')
        options.add_argument('--metrics-recording-only')
        options.add_argument('--mute-audio')
        options.add_argument('--no-pings')
        options.add_argument('--password-store=basic')
        options.add_argument('--disable-features=TranslateUI,BlinkGenPropertyTrees')
        
        # Reducir memoria
        options.add_argument('--disk-cache-size=1')
        options.add_argument('--media-cache-size=1')
        options.add_argument('--aggressive-cache-discard')
        options.add_argument('--disable-cache')
        options.add_argument('--disable-application-cache')
        options.add_argument('--disable-offline-load-stale-cache')
        
        options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
        options.add_experimental_option('useAutomationExtension', False)
        options.add_experimental_option("prefs", {
            "profile.default_content_setting_values": {
                "images": 2,  # No cargar imágenes
                "plugins": 2,
                "popups": 2,
                "geolocation": 2,
                "notifications": 2,
                "media_stream": 2,
            },
            "profile.managed_default_content_settings": {"images": 2}
        })
        
        try:
            chromedriver_path = shutil.which('chromedriver') or '/usr/local/bin/chromedriver'
                
            if not os.path.exists(chromedriver_path):
                add_log(self.session_state, f"ChromeDriver no encontrado", "error")
                return False
            
            service = Service(executable_path=chromedriver_path)
            service.log_path = os.devnull  # Sin logs de chromedriver
            
            self.driver = webdriver.Chrome(service=service, options=options)
            
            # Timeouts más agresivos
            self.driver.set_page_load_timeout(30)  # Antes 90
            self.driver.set_script_timeout(30)     # Antes 90
            self.driver.implicitly_wait(5)         # Antes 15
            
            add_log(self.session_state, "Navegador iniciado", "success")
            return True
            
        except Exception as e:
            add_log(self.session_state, f"Error: {str(e)[:100]}", "error")
            return False
    
    def wait_for_page_load(self, timeout=20):  # Antes 45
        """Espera carga rápida"""
        try:
            WebDriverWait(self.driver, timeout).until(
                lambda d: d.execute_script("return document.readyState") == "complete"
            )
            WebDriverWait(self.driver, 10).until(
                EC.presence_of_element_located((By.TAG_NAME, "input"))
            )
            time.sleep(2)  # Antes 4
            return True
        except TimeoutException:
            add_log(self.session_state, "Timeout carga", "error")
            return False
    
    def find_login_fields(self):
        """Búsqueda rápida de campos"""
        if not self.wait_for_page_load():
            return None, None
        
        username_field = None
        password_field = None
        
        try:
            # PASSWORD
            password_selectors = [
                "input[type='password']",
                "input[name*='password' i]",
                "input[id*='password' i]"
            ]
            
            for selector in password_selectors:
                try:
                    elements = self.driver.find_elements(By.CSS_SELECTOR, selector)
                    for elem in elements:
                        if elem.is_displayed() and elem.is_enabled():
                            password_field = elem
                            break
                    if password_field:
                        break
                except:
                    continue
            
            if not password_field:
                return None, None
            
            # USERNAME
            username_selectors = [
                "input[type='email']",
                "input[type='text']",
                "input[name*='email' i]",
                "input[name*='user' i]"
            ]
            
            for selector in username_selectors:
                try:
                    elements = self.driver.find_elements(By.CSS_SELECTOR, selector)
                    for elem in elements:
                        if (elem.is_displayed() and 
                            elem.is_enabled() and 
                            elem != password_field):
                            username_field = elem
                            break
                    if username_field:
                        break
                except:
                    continue
            
            if not username_field:
                all_inputs = self.driver.find_elements(By.TAG_NAME, "input")
                for inp in all_inputs:
                    inp_type = (inp.get_attribute("type") or "text").lower()
                    if (inp.is_displayed() and 
                        inp.is_enabled() and 
                        inp_type not in ['password', 'hidden', 'submit', 'button'] and
                        inp != password_field):
                        username_field = inp
                        break
            
            return username_field, password_field
                
        except Exception as e:
            add_log(self.session_state, f"Error: {str(e)[:80]}", "error")
            return None, None
    
    def fill_and_submit(self, username_field, password_field, username, password):
        """Llenado más rápido"""
        try:
            # Username (sin tipeo lento)
            username_field.click()
            username_field.clear()
            time.sleep(0.2)
            username_field.send_keys(username)
            
            time.sleep(0.3)
            
            # Password
            password_field.click()
            password_field.clear()
            time.sleep(0.2)
            password_field.send_keys(password)
            
            time.sleep(0.5)
            
            # Submit
            submit_selectors = [
                "//button[@type='submit']",
                "//input[@type='submit']",
                "//button[contains(@class,'submit')]"
            ]
            
            submitted = False
            for selector in submit_selectors:
                try:
                    button = WebDriverWait(self.driver, 2).until(
                        EC.element_to_be_clickable((By.XPATH, selector))
                    )
                    button.click()
                    submitted = True
                    break
                except:
                    continue
            
            if not submitted:
                password_field.send_keys("\n")
            
            return True
            
        except Exception as e:
            add_log(self.session_state, f"Error llenando: {str(e)[:80]}", "error")
            return False
    
    def check_success(self):
        """Verificación rápida"""
        time.sleep(6)  # Antes 10
        
        try:
            current_url = self.driver.current_url
            page_source = self.driver.page_source.lower()
            
            initial_parsed = urlparse(self.initial_url) if self.initial_url else None
            current_parsed = urlparse(current_url)
            
            # Errores explícitos
            error_keywords = [
                "credenciales incorrectas", "contraseña incorrecta",
                "invalid credentials", "wrong password",
                "authentication failed", "login failed"
            ]
            
            for keyword in error_keywords:
                if keyword in page_source:
                    return False
            
            # Campos login aún presentes
            password_fields = self.driver.find_elements(By.CSS_SELECTOR, "input[type='password']")
            if any(pf.is_displayed() for pf in password_fields):
                return False
            
            # URL cambió positivamente
            url_changed = False
            if initial_parsed and current_parsed:
                initial_path = initial_parsed.path.rstrip('/')
                current_path = current_parsed.path.rstrip('/')
                if current_path != initial_path:
                    forbidden = ['login', 'signin', 'error']
                    if not any(fp in current_path.lower() for fp in forbidden):
                        url_changed = True
            
            # Indicadores de éxito
            success_keywords = [
                "dashboard", "bienvenido", "welcome", "logout",
                "perfil", "profile", "account"
            ]
            
            success_count = sum(1 for kw in success_keywords if kw in page_source)
            
            if success_count >= 2 and url_changed:
                return True
            if success_count >= 4:
                return True
            
            return False
            
        except Exception:
            return False
    
    def test_credential(self, username, password):
        """Prueba sin reintentos (para ahorrar recursos)"""
        try:
            self.driver.get(self.target_url)
            time.sleep(3)  # Antes 5
            
            self.initial_url = self.driver.current_url
            self.initial_path = urlparse(self.initial_url).path
            
            user_field, pass_field = self.find_login_fields()
            if not user_field or not pass_field:
                return False
            
            if not self.fill_and_submit(user_field, pass_field, username, password):
                return False
            
            result = self.check_success()
            
            if result:
                add_log(self.session_state, f"VÁLIDA: {username}", "success")
            
            return result
            
        except Exception as e:
            add_log(self.session_state, f"Error: {str(e)[:100]}", "error")
            return False
    
    def cleanup(self):
        """Cierra navegador y libera memoria"""
        if self.driver:
            try:
                self.driver.quit()
            except:
                pass
        gc.collect()  # Forzar recolección de basura

def run_test_thread(session_id, target_url, credentials):
    """Thread de testing optimizado"""
    global active_tests_count
    
    session_state = get_or_create_session(session_id)
    session_state['running'] = True
    session_state['progress'] = 0
    session_state['total'] = len(credentials)
    session_state['logs'] = []
    session_state['results'] = {'success': 0, 'failed': 0, 'valid_credentials': []}
    session_state['last_heartbeat'] = datetime.now()
    
    # Incrementar contador
    with active_tests_lock:
        active_tests_count += 1
    
    tester = SeleniumTester(target_url, session_state, headless=True)
    
    if not tester.setup_driver():
        session_state['running'] = False
        with active_tests_lock:
            active_tests_count -= 1
        return
    
    try:
        for i, (username, password) in enumerate(credentials):
            # Verificar heartbeat
            if session_state['last_heartbeat']:
                time_since = datetime.now() - session_state['last_heartbeat']
                if time_since > timedelta(seconds=30):
                    break
            
            if not session_state['running']:
                break
            
            session_state['current'] = f"{username}:****"
            session_state['progress'] = i + 1
            
            if tester.test_credential(username, password):
                session_state['results']['success'] += 1
                session_state['results']['valid_credentials'].append({
                    'username': username,
                    'password': password
                })
                time.sleep(5)  # Antes 10
            else:
                session_state['results']['failed'] += 1
                time.sleep(2)  # Antes 4-6
            
    except Exception as e:
        add_log(session_state, f"Error: {str(e)[:150]}", "error")
    finally:
        tester.cleanup()
        session_state['running'] = False
        session_state['last_heartbeat'] = None
        
        # Decrementar contador
        with active_tests_lock:
            active_tests_count -= 1

# Limpieza periódica de sesiones
def cleanup_sessions_periodically():
    while True:
        time.sleep(600)  # Cada 10 minutos
        cleanup_old_sessions()

cleanup_thread = threading.Thread(target=cleanup_sessions_periodically, daemon=True)
cleanup_thread.start()

@app.route('/')
def index():
    return send_from_directory('.', 'index.html')

@app.route('/api/start', methods=['POST'])
def start_test():
    global active_tests_count
    
    # Verificar límite de tests concurrentes
    with active_tests_lock:
        if active_tests_count >= MAX_CONCURRENT_TESTS:
            return jsonify({'error': 'Servidor saturado. Intenta en unos minutos.'}), 503
    
    data = request.json
    session_id = data.get('session_id') or str(uuid.uuid4())
    target_url = data.get('target_url')
    credentials_text = data.get('credentials', '')
    
    session_state = get_or_create_session(session_id)
    
    if session_state['running']:
        return jsonify({'error': 'Ya tienes un test corriendo'}), 400
    
    if not target_url:
        return jsonify({'error': 'URL requerida'}), 400
    
    credentials = []
    for line in credentials_text.strip().split('\n'):
        line = line.strip()
        if line and ':' in line and not line.startswith('#'):
            parts = line.split(':', 1)
            if len(parts) == 2:
                username = parts[0].strip()
                password = parts[1].strip()
                if username and password:
                    credentials.append((username, password))
    
    if not credentials:
        return jsonify({'error': 'No hay credenciales válidas'}), 400
    
    # Limitar credenciales por usuario (máximo 100)
    if len(credentials) > 100:
        return jsonify({'error': 'Máximo 100 credenciales por test'}), 400
    
    thread = threading.Thread(target=run_test_thread, args=(session_id, target_url, credentials))
    thread.daemon = True
    thread.start()
    
    return jsonify({'message': 'Test iniciado', 'total': len(credentials), 'session_id': session_id})

@app.route('/api/stop', methods=['POST'])
def stop_test():
    data = request.json
    session_id = data.get('session_id')
    
    if not session_id:
        return jsonify({'error': 'session_id requerido'}), 400
    
    session_state = get_or_create_session(session_id)
    session_state['running'] = False
    return jsonify({'message': 'Test detenido'})

@app.route('/api/status', methods=['GET'])
def get_status():
    session_id = request.args.get('session_id')
    
    if not session_id:
        return jsonify({'error': 'session_id requerido'}), 400
    
    session_state = get_or_create_session(session_id)
    
    if session_state['running']:
        session_state['last_heartbeat'] = datetime.now()
    
    return jsonify(session_state)

@app.route('/api/heartbeat', methods=['POST'])
def heartbeat():
    data = request.json
    session_id = data.get('session_id')
    
    if not session_id:
        return jsonify({'error': 'session_id requerido'}), 400
    
    session_state = get_or_create_session(session_id)
    
    if session_state['running']:
        session_state['last_heartbeat'] = datetime.now()
        return jsonify({'status': 'ok', 'running': True})
    return jsonify({'status': 'ok', 'running': False})

@app.route('/api/clear', methods=['POST'])
def clear_logs():
    data = request.json
    session_id = data.get('session_id')
    
    if not session_id:
        return jsonify({'error': 'session_id requerido'}), 400
    
    session_state = get_or_create_session(session_id)
    session_state['logs'] = []
    session_state['results'] = {'success': 0, 'failed': 0, 'valid_credentials': []}
    return jsonify({'message': 'Logs limpiados'})

@app.route('/api/stats', methods=['GET'])
def get_stats():
    """Endpoint para monitoreo del servidor"""
    with sessions_lock:
        total_sessions = len(user_sessions)
        running_sessions = sum(1 for s in user_sessions.values() if s['running'])
    
    return jsonify({
        'active_tests': active_tests_count,
        'total_sessions': total_sessions,
        'running_sessions': running_sessions,
        'max_concurrent': MAX_CONCURRENT_TESTS
    })

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8080))
    # IMPORTANTE: usar servidor WSGI en producción (gunicorn, uwsgi)
    app.run(host='0.0.0.0', port=port, debug=False, threaded=True)