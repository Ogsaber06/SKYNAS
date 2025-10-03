from flask import Flask, render_template, request, redirect, url_for, session, jsonify, send_from_directory, abort
import os
from werkzeug.utils import secure_filename
import sqlite3
from datetime import datetime, timedelta
import random
import string
import smtplib
from email.mime.text import MIMEText
from datetime import datetime, timedelta
import humanize
import zipfile
import io
from flask import send_file
from datetime import timedelta
from cachelib import SimpleCache
from flask.sessions import SessionInterface
from flask.sessions import SessionMixin
import threading
from collections import defaultdict

# Session cache setup
session_cache = SimpleCache()


app = Flask(__name__)
app.jinja_env.globals.update(humanize=humanize)
app.secret_key = 'your_secret_key_here'

# Add after config settings
app.config['DISK_PATHS'] = [
    '/media/atreem/f62ca288-8e7c-4191-adb2-826f96001911/SKYNAS/user_files/'  # Change these to your actual disk paths
    '/media/atreem/e3ad5ab2-fdb8-4b31-af19-336fa704da1f/user_files/'
]

app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024 * 1024  # For 32GB limit of 1 upload

# app.config['MAX_CONTENT_LENGTH'] = 0  # Disables limit # For unlimited (NOT recommended for security)

app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=2) # time limit of 2 hrs for 1 upload

# app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024 * 1024  # 16GB max upload size

# Define base directory
BASE_DIRECTORY = os.path.abspath("user_files")

EMAIL_SENDER = 'skynas2025@gmail.com'
EMAIL_PASSWORD = 'cvnw ewjq abjn fiam'  # Use environment variable in production
SMTP_SERVER = 'smtp.gmail.com'
SMTP_PORT = 465
SMTP_TIMEOUT = 10 # seconds

def init_db():
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    # Create users table
    c.execute('''CREATE TABLE IF NOT EXISTS users
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                 username TEXT UNIQUE,
                 password TEXT,
                 email TEXT UNIQUE,
                 storage_limit INTEGER DEFAULT 214748364800,  -- 200GB in bytes
                 storage_used INTEGER DEFAULT 0,
                 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    
    # Create logs table with proper columns
    c.execute('''CREATE TABLE IF NOT EXISTS logs
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                 user_id INTEGER,
                 action TEXT,
                 details TEXT,
                 timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    
    # Create OTP verification table
    c.execute('''CREATE TABLE IF NOT EXISTS otp_verification
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                 email TEXT,
                 otp TEXT,
                 purpose TEXT,
                 attempts INTEGER DEFAULT 0,
                 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
    
    # Create storage_requests table
    c.execute('''CREATE TABLE IF NOT EXISTS storage_requests
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                 user_id INTEGER,
                 username TEXT,
                 requested_amount INTEGER DEFAULT 53687091200,  -- 50GB in bytes
                 requested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                 status TEXT DEFAULT 'pending',
                 FOREIGN KEY(user_id) REFERENCES users(id))''')
                 
    # Create groups table
    c.execute('''CREATE TABLE IF NOT EXISTS groups
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                 name TEXT UNIQUE,
                 created_by INTEGER,
                 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                 FOREIGN KEY(created_by) REFERENCES users(id))''')
    
    # Create group_members table
    c.execute('''CREATE TABLE IF NOT EXISTS group_members
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                 group_id INTEGER,
                 user_id INTEGER,
                 joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                 FOREIGN KEY(group_id) REFERENCES groups(id),
                 FOREIGN KEY(user_id) REFERENCES users(id),
                 UNIQUE(group_id, user_id))''')
    
    # Create group_invitations table
    c.execute('''CREATE TABLE IF NOT EXISTS group_invitations
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                 group_id INTEGER,
                 inviter_id INTEGER,
                 invitee_id INTEGER,
                 status TEXT DEFAULT 'pending',
                 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                 FOREIGN KEY(group_id) REFERENCES groups(id),
                 FOREIGN KEY(inviter_id) REFERENCES users(id),
                 FOREIGN KEY(invitee_id) REFERENCES users(id))''')
    
    # Create indexes
    c.execute("CREATE INDEX IF NOT EXISTS idx_logs_user_id ON logs(user_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON logs(timestamp)")
    
    # Create superuser if not exists
    c.execute("SELECT * FROM users WHERE username = 'iit'")
    if not c.fetchone():
        c.execute("INSERT INTO users (username, password, email) VALUES (?, ?, ?)", 
                 ('iit', 'b', 'skynas2025@gmail.com'))
                 
    # Add owner_id to files (we'll use this to track who uploaded files)
    # This requires a migration for existing installations
    try:
        c.execute("ALTER TABLE files ADD COLUMN owner_id INTEGER")
    except sqlite3.OperationalError:
        pass  # Column already exists
    
    conn.commit()
    conn.close()
    
# Call init_db at startup
init_db()

# Disk management class
class DiskManager:
    def __init__(self):
        self.disk_usage = {}
        self.update_disk_usage()
        
    def update_disk_usage(self):
        self.disk_usage = {}
        for i, disk_path in enumerate(app.config['DISK_PATHS']):
            total = 0
            try:
                if os.path.exists(disk_path):
                    # Calculate individual user storage
                    for username in os.listdir(disk_path):
                        user_path = os.path.join(disk_path, username)
                        if os.path.isdir(user_path):
                            for dirpath, dirnames, filenames in os.walk(user_path):
                                for f in filenames:
                                    fp = os.path.join(dirpath, f)
                                    total += os.path.getsize(fp)
                    
                    # Calculate group storage
                    for group_folder in [f for f in os.listdir(disk_path) if f.startswith('group_')]:
                        group_path = os.path.join(disk_path, group_folder)
                        if os.path.isdir(group_path):
                            for dirpath, dirnames, filenames in os.walk(group_path):
                                for f in filenames:
                                    fp = os.path.join(dirpath, f)
                                    total += os.path.getsize(fp)
                
                self.disk_usage[f'disk{i+1}'] = total
            except Exception as e:
                print(f"Error calculating disk usage for {disk_path}: {str(e)}")
                self.disk_usage[f'disk{i+1}'] = 0
    
    def get_group_folder(self, group_id, disk_name=None):
        """Get the group folder path, optionally on a specific disk"""
        if disk_name:
            return os.path.join(self.get_disk_path(disk_name), f"group_{group_id}")
        else:
            disk = self.get_least_used_disk()
            return os.path.join(self.get_disk_path(disk), f"group_{group_id}")
            
    def get_least_used_disk(self):
        self.update_disk_usage()
        return min(self.disk_usage.items(), key=lambda x: x[1])[0]
    
    def get_disk_path(self, disk_name):
        """Get the full path for a disk by its name (disk1, disk2, etc.)"""
        disk_num = int(disk_name[4:]) - 1  # Convert 'disk1' to 0, etc.
        return app.config['DISK_PATHS'][disk_num]
    
    def get_user_folder(self, username, disk_name=None):
        """Get the user folder path, optionally on a specific disk"""
        if disk_name:
            return os.path.join(self.get_disk_path(disk_name), username)
        else:
            # Return path on least used disk
            disk = self.get_least_used_disk()
            return os.path.join(self.get_disk_path(disk), username)
    
    def find_file(self, username, filepath):
        """Search for a file across all disks"""
        for disk_path in app.config['DISK_PATHS']:
            full_path = os.path.join(disk_path, username, filepath)
            if os.path.exists(full_path):
                return full_path
        return None
        
disk_manager = DiskManager()

# Add this function to periodically update storage
def update_storage_usage():
    with app.app_context():
        conn = sqlite3.connect('database.db')
        c = conn.cursor()
        c.execute("SELECT username FROM users")
        users = c.fetchall()
        
        for user in users:
            username = user[0]
            total_size = 0
            for disk_path in app.config['DISK_PATHS']:
                user_folder = os.path.join(disk_path, username)
                if os.path.exists(user_folder):
                    for dirpath, dirnames, filenames in os.walk(user_folder):
                        for f in filenames:
                            fp = os.path.join(dirpath, f)
                            total_size += os.path.getsize(fp)
            
            c.execute("UPDATE users SET storage_used=? WHERE username=?", (total_size, username))
        
        conn.commit()
        conn.close()
        
        # Update disk usage
        disk_manager.update_disk_usage()
    
    # Schedule next update
    threading.Timer(60, update_storage_usage).start()

# Start the updater when app starts
update_storage_usage()

# Helper functions
def get_user_id(username):
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("SELECT id FROM users WHERE username = ?", (username,))
    user_id = c.fetchone()
    conn.close()
    return user_id[0] if user_id else None

def log_action(user_id, action, details=None):
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        # Get username and email for logging
        c.execute("SELECT username, email FROM users WHERE id = ?", (user_id,))
        user = c.fetchone()
        
        if user:
            username = user[0] if user[0] else f"Unknown (ID: {user_id})"
            email = user[1] if user[1] else "No email"
        else:
            username = f"Unknown (ID: {user_id})"
            email = "No email"

        # Insert into database logs with consistent timestamp
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        c.execute("INSERT INTO logs (user_id, action, details, timestamp) VALUES (?, ?, ?, ?)", 
                 (user_id, action, details, timestamp))
        conn.commit()
        
        # Write to server.log
        with open('server.log', 'a') as f:
            log_message = f"{timestamp} - User '{username}' (Email: {email}) - {action}"
            if details:
                log_message += f" - {details}"
            f.write(log_message + "\n")
            
    except Exception as e:
        print(f"Error logging action: {str(e)}")
        with open('server.log', 'a') as f:
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            f.write(f"{timestamp} - ERROR logging action - {action} - User ID: {user_id} - Error: {str(e)}\n")
    finally:
        conn.close()

def sanitize_path(path):
    """Sanitize file paths to prevent directory traversal"""
    if not path:
        return ""
    path = path.replace('../', '').replace('..\\', '')
    return path.replace('\0', '')
        
def get_user_storage(username):
    total_size = 0
    for disk_path in app.config['DISK_PATHS']:
        user_folder = os.path.join(disk_path, username)
        if os.path.exists(user_folder):
            for dirpath, dirnames, filenames in os.walk(user_folder):
                for f in filenames:
                    fp = os.path.join(dirpath, f)
                    total_size += os.path.getsize(fp)
    return total_size

def get_all_users():
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("SELECT id, username, password FROM users WHERE username != 'iit'")
    users = c.fetchall()
    conn.close()
    return users

def get_user_logs(user_id):
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("SELECT action, timestamp FROM logs WHERE user_id = ? ORDER BY timestamp DESC", (user_id,))
    logs = c.fetchall()
    conn.close()
    return logs
    
def get_subdirectories(username, path):
    subdirs = []
    for disk_path in app.config['DISK_PATHS']:
        user_folder = os.path.join(disk_path, username)
        full_path = os.path.join(user_folder, path)
        
        if os.path.exists(full_path):
            try:
                for item in sorted(os.listdir(full_path)):
                    item_path = os.path.join(full_path, item)
                    if os.path.isdir(item_path):
                        rel_path = os.path.join(path, item) if path else item
                        rel_path = rel_path.replace(os.sep, '/')
                        subdirs.append({
                            'name': item,
                            'path': rel_path
                        })
            except Exception as e:
                print(f"Error listing directory {full_path}: {str(e)}")
                continue
    
    # Remove duplicates if the same folder exists on multiple disks
    seen = set()
    unique_subdirs = []
    for d in subdirs:
        if d['path'] not in seen:
            seen.add(d['path'])
            unique_subdirs.append(d)
    
    return unique_subdirs
    
# Add these utility functions
def get_file_type(filename):
    ext = os.path.splitext(filename)[1].lower()
    if ext in ['.pdf','.doc','.docx','.txt','.xls','.xlsx','.ppt','.pptx']:
        return 'documents'
    elif ext in ['.jpg','.jpeg','.png','.gif','.bmp','.svg','.webp']:
        return 'images'
    elif ext in ['.mp4','.mov','.avi','.mkv','.webm','.flv']:
        return 'videos'
    elif ext in ['.mp3','.wav','.ogg','.m4a','.flac']:
        return 'audio'
    else:
        return 'other'

def get_user_files_by_type(username, file_type=None):
    files = []
    for disk_path in app.config['DISK_PATHS']:
        user_folder = os.path.join(disk_path, username)
        if os.path.exists(user_folder):
            for dirpath, dirnames, filenames in os.walk(user_folder):
                for f in filenames:
                    if not file_type or get_file_type(f) == file_type:
                        files.append({
                            'name': f,
                            'path': os.path.relpath(os.path.join(dirpath, f), user_folder),
                            'size': os.path.getsize(os.path.join(dirpath, f)),
                            'modified': os.path.getmtime(os.path.join(dirpath, f)),
                            'disk': os.path.basename(disk_path)
                        })
    return files

def get_group_files(group_id, path=''):
    """Get files for a specific group"""
    files = []
    for disk_path in app.config['DISK_PATHS']:
        group_folder = os.path.join(disk_path, f"group_{group_id}")
        full_path = os.path.join(group_folder, path)
        
        if os.path.exists(full_path):
            for item in sorted(os.listdir(full_path)):
                item_path = os.path.join(full_path, item)
                if os.path.isdir(item_path):
                    # Handle directories if needed
                    pass
                else:
                    # Extract owner from filename (format: owner_filename or filename_owner)
                    filename = item
                    owner = None
                    if '_' in item:
                        parts = item.split('_')
                        if len(parts[0]) > 3:  # Minimum username length
                            owner = parts[0]
                        elif len(parts[-1]) > 3:
                            owner = parts[-1]
                    
                    files.append({
                        'name': item,
                        'size': humanize.naturalsize(os.path.getsize(item_path)),
                        'modified': datetime.fromtimestamp(os.path.getmtime(item_path)).strftime('%Y-%m-%d %H:%M:%S'),
                        'path': os.path.join(path, item) if path else item,
                        'owner': owner
                    })
    return files

def verify_group_membership(user_id, group_id):
    """Check if user is a member of the group"""
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("SELECT 1 FROM group_members WHERE user_id = ? AND group_id = ?", (user_id, group_id))
    result = c.fetchone() is not None
    conn.close()
    return result

def get_group_file_owner(filename, group_id):
    """Get the owner of a group file"""
    # In a real implementation, this would query a database table
    # For this example, we'll parse the filename
    if '_' in filename:
        parts = filename.split('_')
        if len(parts[0]) > 3:  # Minimum username length
            return parts[0]
        elif len(parts[-1]) > 3:
            return parts[-1]
    return None


# Custom session interface
class CustomSession(dict, SessionMixin):
    """Custom session class that implements all required methods"""
    def __init__(self, initial=None, sid=None, permanent=None):
        super().__init__(initial or {})
        self.sid = sid
        self.permanent = permanent if permanent is not None else False

    # The following methods are already provided by dict:
    # __delitem__, __getitem__, __iter__, __len__, __setitem__

class CustomSessionInterface(SessionInterface):
    def open_session(self, app, request):
        sid = request.cookies.get(app.config.get('SESSION_COOKIE_NAME', 'session'))
        if sid:
            session_data = session_cache.get(sid) or {}
            session = CustomSession(initial=session_data, sid=sid, permanent=session_data.get('_permanent', False))
            return session
        return CustomSession()  # Return an empty session object

    def save_session(self, app, session, response):
        domain = self.get_cookie_domain(app)
        if not session:
            if session.sid:
                session_cache.delete(session.sid)
            response.delete_cookie(app.config.get('SESSION_COOKIE_NAME', 'session'), domain=domain)
            return
        
        # Get or generate session ID
        sid = session.setdefault('sid', str(os.urandom(16).hex()))
        # Store the permanent flag in the session
        session['_permanent'] = session.permanent
        session_cache.set(sid, dict(session), timeout=int(timedelta(days=1).total_seconds()))
        
        cookie_exp = self.get_expiration_time(app, session)
        response.set_cookie(
            app.config.get('SESSION_COOKIE_NAME', 'session'),
            sid,
            expires=cookie_exp,
            httponly=True,
            domain=domain
        )

# Set the custom session interface
app.session_interface = CustomSessionInterface()

# Routes
@app.route('/')
def home():
    if 'username' in session:
        if session['username'] == 'iit':
            return redirect(url_for('admin_dashboard'))
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        
        conn = sqlite3.connect('database.db')
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE username = ? AND password = ?", (username, password))
        user = c.fetchone()
        conn.close()
        
        if user:
            session['username'] = username
            user_id = get_user_id(username)
            log_action(user_id, 'login')
            if username == 'iit':
                return redirect(url_for('admin_dashboard'))
            return redirect(url_for('dashboard'))
        else:
            return render_template('login.html', error="Invalid username or password")
    
    return render_template('login.html')
    
@app.route('/send_otp', methods=['POST'])
def send_otp():
    data = request.get_json()
    email = data.get('email')
    purpose = data.get('purpose', 'signup')
    
    if not email:
        return jsonify({'error': 'Email is required'}), 400
    
    # Generate random 6-digit OTP
    otp = ''.join(random.choices(string.digits, k=6))
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        # Get current timestamp in consistent format
        current_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        # Check if OTP already exists for this email
        c.execute("SELECT * FROM otp_verification WHERE email = ? AND purpose = ?", (email, purpose))
        existing_otp = c.fetchone()
        
        if existing_otp:
            # Check if we should allow resend (at least 1 minute since last attempt)
            last_attempt = datetime.strptime(existing_otp[5], '%Y-%m-%d %H:%M:%S')
            if datetime.now() < last_attempt + timedelta(minutes=1):
                return jsonify({
                    'error': f'Please wait {60 - (datetime.now() - last_attempt).seconds} seconds before requesting a new OTP'
                }), 429
            
            # Update existing OTP with current timestamp
            c.execute("""
                UPDATE otp_verification 
                SET otp = ?, attempts = attempts + 1, created_at = ?
                WHERE email = ? AND purpose = ?
            """, (otp, current_time, email, purpose))
        else:
            # Insert new OTP with current timestamp
            c.execute("""
                INSERT INTO otp_verification (email, otp, purpose, attempts, created_at)
                VALUES (?, ?, ?, 1, ?)
            """, (email, otp, purpose, current_time))
        
        conn.commit()
        
        # Send email with OTP
        msg = MIMEText(f"""
        Your SKYNAS verification code is: {otp}
        
        This code is valid for 10 minutes. Please do not share it with anyone.
        
        If you didn't request this code, please ignore this email.
        """)
        msg['Subject'] = 'SKYNAS Verification Code'
        msg['From'] = EMAIL_SENDER
        msg['To'] = email
        
        try:
            with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT, timeout=SMTP_TIMEOUT) as server:
                server.login(EMAIL_SENDER, EMAIL_PASSWORD)
                server.sendmail(EMAIL_SENDER, [email], msg.as_string())
                
            return jsonify({
                'success': True, 
                'message': 'OTP sent successfully',
                'email': email  # Return masked email for display
            })
            
        except smtplib.SMTPException as e:
            error_msg = f'Failed to send email: {str(e)}'
            if "Application-specific password required" in str(e):
                error_msg += " (Please check your Google account settings)"
            return jsonify({'error': error_msg}), 500
            
        except Exception as e:
            return jsonify({'error': f'Email sending error: {str(e)}'}), 500
            
    except Exception as e:
        return jsonify({'error': f'Database error: {str(e)}'}), 500
        
    finally:
        conn.close()

def verify_otp(email, otp, purpose):
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        # Get the most recent OTP for this email and purpose
        c.execute("""
            SELECT otp, created_at 
            FROM otp_verification 
            WHERE email = ? AND purpose = ?
            ORDER BY created_at DESC
            LIMIT 1
        """, (email, purpose))
        result = c.fetchone()
        
        if not result:
            return {'error': 'No OTP found for this email'}
        
        stored_otp, created_at = result
        
        # Handle different timestamp formats
        if isinstance(created_at, str):
            try:
                expiry_time = datetime.strptime(created_at, '%Y-%m-%d %H:%M:%S') + timedelta(minutes=10)
            except ValueError:
                expiry_time = datetime.strptime(created_at, '%Y-%m-%d %H:%M:%S.%f') + timedelta(minutes=10)
        elif isinstance(created_at, (int, float)):
            expiry_time = datetime.fromtimestamp(created_at) + timedelta(minutes=10)
        else:
            return {'error': 'Invalid timestamp format'}
        
        if datetime.now() > expiry_time:
            return {'error': 'OTP has expired'}
        
        if stored_otp != otp:
            return {'error': 'Invalid OTP'}
        
        return {'success': True, 'message': 'OTP verified successfully'}
    except Exception as e:
        return {'error': f'Verification error: {str(e)}'}
    finally:
        conn.close()
        
def pretty_storage_display(size_bytes):
    """
    Convert storage size in bytes to human-readable format with clean numbers
    while keeping actual storage calculations precise
    """
    # Actual precise calculation (for internal use)
    actual_size = humanize.naturalsize(size_bytes)
    
    # Clean display versions
    if size_bytes >= 214748364800:  # 200GB in bytes
        return "200.0 GB"
    elif size_bytes >= 53687091200:  # 50GB in bytes
        return "50.0 GB"
    else:
        return actual_size  # Fallback to regular humanize for other sizes
    
@app.route('/search')
def search():
    if 'username' not in session:
        return redirect(url_for('login'))

    is_superuser = session['username'] == 'iit'
    matches = []
    group_id = request.args.get('group_id')  # New: optional group ID

    query = request.args.get('q', '').lower()

    # Determine search scope
    if group_id:
        # Search within a specific group
        search_paths = [os.path.join(disk_path, f"group_{group_id}") 
                       for disk_path in app.config['DISK_PATHS']]
    else:
        # Search across all users (for admin) or just current user
        if is_superuser:
            search_paths = app.config['DISK_PATHS']
        else:
            search_paths = [os.path.join(disk_path, session['username']) 
                          for disk_path in app.config['DISK_PATHS']]

    # Search across all relevant paths
    for disk_path in search_paths:
        if not os.path.exists(disk_path):
            continue
            
        for root, dirs, files in os.walk(disk_path):
            for name in dirs + files:
                if query in name.lower():
                    full_path = os.path.join(root, name)
                    rel_path = os.path.relpath(full_path, disk_path)
                    
                    # Determine if this is a group or user file
                    if os.path.basename(disk_path).startswith('group_'):
                        # Group file - extract group ID
                        group_id = os.path.basename(disk_path).split('_')[1]
                        owner = None
                        # In a real implementation, you'd look up the owner from database
                        if '_' in name:
                            potential_owner = name.split('_')[0]
                            owner = potential_owner if len(potential_owner) > 3 else None
                    else:
                        # User file
                        user = os.path.basename(disk_path)
                        group_id = None
                        owner = user
                    
                    matches.append({
                        'name': name,
                        'path': rel_path.replace(os.sep, '/'),
                        'is_dir': os.path.isdir(full_path),
                        'group_id': group_id,
                        'owner': owner
                    })

    return render_template('search_results.html', 
                         query=query, 
                         results=matches, 
                         is_superuser=is_superuser,
                         current_group=group_id)

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        email = request.form['email']
        otp = request.form['otp']
        
        if not all([username, password, email, otp]):
            return render_template('signup.html', error="All fields are required")
        
        if username == 'iit':
            return render_template('signup.html', error="This username is reserved")
        
        # Verify OTP first
        verify_response = verify_otp(email, otp, 'signup')
        if not verify_response.get('success'):
            return render_template('signup.html', error=verify_response.get('error', 'OTP verification failed'))
        
        conn = sqlite3.connect('database.db')
        c = conn.cursor()
        
        try:
            # Check for existing email
            c.execute("SELECT username FROM users WHERE email = ?", (email,))
            if c.fetchone():
                conn.close()
                return render_template('signup.html', error="Email already registered")
            
            # Insert new user without first_name
            c.execute("INSERT INTO users (username, password, email) VALUES (?, ?, ?)", 
                     (username, password, email))
            
            # Create user directory on the least used disk
            user_folder = disk_manager.get_user_folder(username)
            os.makedirs(user_folder, exist_ok=True)
            
            conn.commit()
            return redirect(url_for('login'))
        except sqlite3.IntegrityError as e:
            error_msg = "Username already exists" if "username" in str(e) else "Email already registered"
            return render_template('signup.html', error=error_msg)
        finally:
            conn.close()
    
    return render_template('signup.html')

@app.route('/dashboard')
def dashboard():
    if 'username' not in session:
        return redirect(url_for('login'))
    
    # Check if superuser is viewing another user's files
    is_superuser_view = session.get('username') == 'iit' and 'viewing_as' in session
    username = session['viewing_as'] if is_superuser_view else session['username']
    
    current_dir = request.args.get('dir', '')
    
    # Initialize variables to collect files from all disks
    files = []
    dirs = []
    parent_dir = None
    
    # Search through all disk paths
    for disk_path in app.config['DISK_PATHS']:
        user_folder = os.path.join(disk_path, username)
        full_path = os.path.join(user_folder, current_dir)
        
        # Security check - prevent directory traversal
        if not os.path.abspath(full_path).startswith(os.path.abspath(user_folder)):
            continue
        
        if os.path.exists(full_path):
            # Get parent directory path (only once)
            if parent_dir is None:
                parent_dir = os.path.dirname(current_dir) if current_dir else None
            
            # List directory contents
            try:
                for item in sorted(os.listdir(full_path)):
                    item_path = os.path.join(full_path, item)
                    if os.path.isdir(item_path):
                        # Check if we've already seen this directory
                        existing_dir = next((d for d in dirs if d['name'] == item), None)
                        if not existing_dir:
                            dirs.append({
                                'name': item,
                                'path': os.path.join(current_dir, item) if current_dir else item,
                                'disk': os.path.basename(disk_path)
                            })
                    else:
                        # Check if we've already seen this file
                        existing_file = next((f for f in files if f['name'] == item), None)
                        if not existing_file:
                            files.append({
                                'name': item,
                                'size': humanize.naturalsize(os.path.getsize(item_path)),
                                'modified': datetime.fromtimestamp(os.path.getmtime(item_path)).strftime('%Y-%m-%d %H:%M:%S'),
                                'path': os.path.join(current_dir, item) if current_dir else item,
                                'disk': os.path.basename(disk_path)
                            })
            except OSError as e:
                print(f"Error reading directory {full_path}: {str(e)}")
                continue
    
    # Get storage information from database
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("SELECT storage_used, storage_limit FROM users WHERE username = ?", (username,))
    storage_data = c.fetchone()
    conn.close()
    
    if storage_data:
        storage_used, storage_limit = storage_data
    else:
        # Create user storage record if it doesn't exist
        storage_used = 0
        storage_limit = 214748364800  # Default 200GB
        conn = sqlite3.connect('database.db')
        c = conn.cursor()
        c.execute(
            "INSERT INTO users (username, storage_used, storage_limit) VALUES (?, ?, ?)",
            (username, storage_used, storage_limit)
        )
        conn.commit()
        conn.close()
    
    return render_template('dashboard.html', 
                         username=username,
                         total_size=pretty_storage_display(storage_used),
                         storage_limit=pretty_storage_display(storage_limit),
                         storage_used_num=storage_used,
                         storage_limit_num=storage_limit,
                         files=files,
                         dirs=dirs,
                         current_dir=current_dir,
                         parent_dir=parent_dir,
                         is_superuser_view=is_superuser_view)

def find_file_disk(username, filepath):
    for disk_path in app.config['DISK_PATHS']:
        full_path = os.path.join(disk_path, username, filepath)
        if os.path.exists(full_path):
            return disk_path
    return None

@app.route('/admin')
def admin_dashboard():
    if 'username' not in session or session['username'] != 'iit':
        return redirect(url_for('login'))
    
    # Update disk usage before displaying
    disk_manager.update_disk_usage()
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    # Get all users with all fields
    c.execute("SELECT id, username, password, email, storage_used, storage_limit FROM users WHERE username != 'iit'")
    users = c.fetchall()
    
    # Calculate total storage used
    total_storage = 0
    user_data = []
    
    for user in users:
        user_id, username, password, email, storage_used, storage_limit = user
        storage = storage_used  # Using the value from the database
        total_storage += storage
        logs = get_user_logs(user_id)
        login_count = len([log for log in logs if log[0] == 'login'])
        
        user_data.append({
            'id': user_id,
            'username': username,
            'password': password,
            'email': email,
            'storage': humanize.naturalsize(storage),
            'storage_used': storage_used,
            'storage_limit': storage_limit,
            'login_count': login_count,
            'last_login': logs[0][1] if logs else 'Never'
        })
    
    # Get login analytics data
    c.execute("""
        SELECT strftime('%H', timestamp) as hour, COUNT(*) as count 
        FROM logs 
        WHERE action = 'login'
        GROUP BY hour
        ORDER BY hour
    """)
    login_by_hour = c.fetchall()
    
    c.execute("""
        SELECT strftime('%Y-%m-%d', timestamp) as date, COUNT(*) as count 
        FROM logs 
        WHERE action = 'login' 
        AND date >= date('now', '-7 days')
        GROUP BY date
        ORDER BY date
    """)
    login_by_day = c.fetchall()
    
    c.execute("""
        SELECT u.username, COUNT(l.id) as login_count
        FROM users u
        LEFT JOIN logs l ON u.id = l.user_id AND l.action = 'login'
        GROUP BY u.username
        ORDER BY login_count DESC
    """)
    user_logins = c.fetchall()
    
    # Get storage requests - fixed query
    c.execute('''SELECT sr.id, sr.username, sr.requested_at, 
                        u.storage_used, u.storage_limit
                 FROM storage_requests sr
                 JOIN users u ON sr.user_id = u.id
                 WHERE sr.status = 'pending'
                 ORDER BY sr.requested_at''')
    
    storage_requests = [{
        'id': row[0],
        'username': row[1],
        'requested_at': row[2],
        'storage_used': humanize.naturalsize(row[3]),
        'storage_limit': humanize.naturalsize(row[4])
    } for row in c.fetchall()]    
    
    conn.close()
    
    return render_template('admin.html',
                         users=user_data,
                         storage_requests=storage_requests,
                         total_users=len(users),
                         total_storage=humanize.naturalsize(total_storage),
                         login_by_hour=login_by_hour,
                         login_by_day=login_by_day,
                         user_logins=user_logins,
                         is_superuser_view=True,
                         disk_manager=disk_manager,
                         humanize=humanize)

@app.route('/logout')
def logout():
    if 'username' in session:
        user_id = get_user_id(session['username'])
        if user_id:
            log_action(user_id, 'logout')
        session.pop('username', None)
        session.pop('viewing_as', None)  # Clear viewing_as session
    return redirect(url_for('login'))

@app.route('/upload', methods=['POST'])
def upload():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    current_dir = sanitize_path(request.form.get('current_dir', ''))
    group_id = request.form.get('group_id')  # New: optional group ID
    
    # Check storage limits
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    # Get user ID for owner tracking
    c.execute("SELECT id FROM users WHERE username = ?", (username,))
    user_id = c.fetchone()[0]
    
    if group_id:
        # Verify user is in the group
        c.execute("SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?",
                 (group_id, user_id))
        if not c.fetchone():
            conn.close()
            return jsonify({'error': 'Not a member of this group'}), 403
        
        # Group uploads don't count against individual storage
        storage_limit = float('inf')
        storage_used = 0
    else:
        # Individual upload - check storage limits
        c.execute("SELECT storage_limit, storage_used FROM users WHERE username = ?", (username,))
        user = c.fetchone()
        if not user:
            conn.close()
            return jsonify({'error': 'User not found'}), 404
        storage_limit, storage_used = user
    
    # Calculate total size of files being uploaded
    try:
        total_upload_size = sum(f.content_length for f in request.files.getlist('files'))
    except AttributeError:
        conn.close()
        return jsonify({'error': 'Invalid file upload'}), 400
    
    if not group_id and storage_used + total_upload_size > storage_limit:
        conn.close()
        return jsonify({
            'error': f'Storage limit exceeded. You have {humanize.naturalsize(storage_limit - storage_used)} remaining',
            'limit': storage_limit,
            'used': storage_used
        }), 400
    
    # Get disk path - different for groups
    if group_id:
        selected_disk = disk_manager.get_least_used_disk()
        user_folder = os.path.join(disk_manager.get_disk_path(selected_disk), f"group_{group_id}")
    else:
        selected_disk = disk_manager.get_least_used_disk()
        user_folder = disk_manager.get_user_folder(username, selected_disk)
    
    full_path = os.path.join(user_folder, current_dir)
    
    # Create directory if it doesn't exist
    try:
        os.makedirs(full_path, exist_ok=True)
    except OSError as e:
        conn.close()
        return jsonify({'error': f'Could not create directory: {str(e)}'}), 500
    
    if 'files' not in request.files:
        conn.close()
        return jsonify({'error': 'No files uploaded'}), 400
    
    files = request.files.getlist('files')
    responses = []
    
    for file in files:
        if file.filename == '':
            continue
        
        filename = secure_filename(file.filename)
        filepath = os.path.join(full_path, filename)
        
        # Handle duplicate filenames
        counter = 1
        name, ext = os.path.splitext(filename)
        while os.path.exists(filepath):
            filename = f"{name}_{counter}{ext}"
            filepath = os.path.join(full_path, filename)
            counter += 1
        
        try:
            file.save(filepath)
            
            # Record file ownership if in group
            if group_id:
                # In a real implementation, you'd store this in a database
                # For simplicity, we'll just include it in the response
                owner = username
            else:
                owner = None
            
            responses.append({
                'name': filename,
                'path': os.path.join(current_dir, filename) if current_dir else filename,
                'disk': selected_disk,
                'owner': owner
            })
        except Exception as e:
            conn.close()
            return jsonify({'error': f'Failed to save file {filename}: {str(e)}'}), 500
    
    # Update storage used in database (only for individual uploads)
    if not group_id:
        try:
            # Calculate new storage used (add the actual size of saved files)
            actual_size = sum(os.path.getsize(os.path.join(full_path, f['name'])) for f in responses)
            new_storage_used = storage_used + actual_size
            
            c.execute("UPDATE users SET storage_used = ? WHERE username = ?", 
                     (new_storage_used, username))
            conn.commit()
        except Exception as e:
            conn.close()
            return jsonify({'error': f'Failed to update storage: {str(e)}'}), 500
    
    conn.close()
    return jsonify({'files': responses})
    
# modify the request_storage route:
@app.route('/request_storage', methods=['POST'])
def request_storage():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    user_id = get_user_id(username)
    
    try:
        data = request.get_json()
        # Check if this is just a status check
        if data.get('check_only'):
            conn = sqlite3.connect('database.db')
            c = conn.cursor()
            c.execute("""
                SELECT id FROM storage_requests 
                WHERE user_id = ? AND status = 'pending'
            """, (user_id,))
            pending = c.fetchone() is not None
            conn.close()
            return jsonify({'pending': pending})
        
        requested_amount = 50 * 1024**3  # Fixed 50GB request
        
        conn = sqlite3.connect('database.db')
        c = conn.cursor()
        
        # Check for existing pending request
        c.execute("""
            SELECT id FROM storage_requests 
            WHERE user_id = ? AND status = 'pending'
            LIMIT 1
        """, (user_id,))
        
        if c.fetchone():
            conn.close()
            return jsonify({
                'success': False,
                'pending': True,
                'message': 'You already have a pending storage request'
            }), 400
        
        # Create new request
        c.execute("""
            INSERT INTO storage_requests (user_id, username, requested_amount)
            VALUES (?, ?, ?)
        """, (user_id, username, requested_amount))
        
        conn.commit()
        return jsonify({
            'success': True,
            'pending': False,
            'message': '50GB storage request submitted to admin'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500
    finally:
        conn.close()

# Group management routes
@app.route('/create_group', methods=['POST'])
def create_group():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    group_name = request.json.get('name')
    
    if not group_name:
        return jsonify({'error': 'Group name is required'}), 400
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        # Get user ID
        c.execute("SELECT id FROM users WHERE username = ?", (username,))
        user_id = c.fetchone()[0]
        
        # Create group
        c.execute("INSERT INTO groups (name, created_by) VALUES (?, ?)", 
                 (group_name, user_id))
        group_id = c.lastrowid
        
        # Add creator as first member
        c.execute("INSERT INTO group_members (group_id, user_id) VALUES (?, ?)",
                 (group_id, user_id))
        
        conn.commit()
        
        # Create group folder on all disks
        for disk_path in app.config['DISK_PATHS']:
            group_folder = os.path.join(disk_path, f"group_{group_id}")
            os.makedirs(group_folder, exist_ok=True)
        
        return jsonify({
            'success': True,
            'group': {
                'id': group_id,
                'name': group_name
            }
        })
    except sqlite3.IntegrityError:
        return jsonify({'error': 'Group name already exists'}), 400
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/invite_to_group', methods=['POST'])
def invite_to_group():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    inviter = session['username']
    invitee_username = request.json.get('username')
    group_id = request.json.get('group_id')
    
    if not all([invitee_username, group_id]):
        return jsonify({'error': 'Username and group ID are required'}), 400
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        # Check if inviter is in the group
        c.execute("""SELECT 1 FROM group_members gm
                    JOIN users u ON gm.user_id = u.id
                    WHERE u.username = ? AND gm.group_id = ?""",
                 (inviter, group_id))
        if not c.fetchone():
            return jsonify({'error': 'You are not a member of this group'}), 403
        
        # Check if invitee exists
        c.execute("SELECT id FROM users WHERE username = ?", (invitee_username,))
        invitee = c.fetchone()
        if not invitee:
            return jsonify({'error': 'User not found'}), 404
        invitee_id = invitee[0]
        
        # Check if already a member
        c.execute("SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?",
                 (group_id, invitee_id))
        if c.fetchone():
            return jsonify({'error': 'User is already in this group'}), 400
        
        # Check for existing invitation
        c.execute("""SELECT 1 FROM group_invitations 
                    WHERE group_id = ? AND invitee_id = ? AND status = 'pending'""",
                 (group_id, invitee_id))
        if c.fetchone():
            return jsonify({'error': 'Invitation already pending'}), 400
        
        # Get inviter ID
        c.execute("SELECT id FROM users WHERE username = ?", (inviter,))
        inviter_id = c.fetchone()[0]
        
        # Create invitation
        c.execute("""INSERT INTO group_invitations 
                    (group_id, inviter_id, invitee_id)
                    VALUES (?, ?, ?)""",
                 (group_id, inviter_id, invitee_id))
        
        conn.commit()
        
        # Send notification email
        c.execute("SELECT email FROM users WHERE id = ?", (invitee_id,))
        invitee_email = c.fetchone()[0]
        
        c.execute("SELECT name FROM groups WHERE id = ?", (group_id,))
        group_name = c.fetchone()[0]
        
        msg = MIMEText(f"""
        You have been invited to join the group "{group_name}" on SKYNAS by {inviter}.
        
        Please log in to your account to accept or decline the invitation.
        """)
        msg['Subject'] = f'Invitation to join {group_name}'
        msg['From'] = EMAIL_SENDER
        msg['To'] = invitee_email
        
        try:
            with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT, timeout=SMTP_TIMEOUT) as server:
                server.login(EMAIL_SENDER, EMAIL_PASSWORD)
                server.sendmail(EMAIL_SENDER, [invitee_email], msg.as_string())
        except Exception as e:
            print(f"Failed to send invitation email: {str(e)}")
        
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/handle_invitation', methods=['POST'])
def handle_invitation():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    invitation_id = request.json.get('invitation_id')
    action = request.json.get('action')  # 'accept' or 'decline'
    
    if not all([invitation_id, action]):
        return jsonify({'error': 'Invitation ID and action are required'}), 400
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        # Get invitation
        c.execute("""SELECT gi.id, gi.group_id, gi.inviter_id, g.name
                    FROM group_invitations gi
                    JOIN groups g ON gi.group_id = g.id
                    JOIN users u ON gi.invitee_id = u.id
                    WHERE gi.id = ? AND u.username = ? AND gi.status = 'pending'""",
                 (invitation_id, username))
        invitation = c.fetchone()
        
        if not invitation:
            return jsonify({'error': 'Invitation not found or already handled'}), 404
        
        inv_id, group_id, inviter_id, group_name = invitation
        
        # Get user ID
        c.execute("SELECT id FROM users WHERE username = ?", (username,))
        user_id = c.fetchone()[0]
        
        if action == 'accept':
            # Add to group
            c.execute("INSERT INTO group_members (group_id, user_id) VALUES (?, ?)",
                     (group_id, user_id))
            
            # Notify group members
            c.execute("""SELECT u.email FROM users u
                        JOIN group_members gm ON u.id = gm.user_id
                        WHERE gm.group_id = ? AND u.id != ?""",
                     (group_id, user_id))
            members = c.fetchall()
            
            msg = MIMEText(f"""
            {username} has joined the group "{group_name}".
            """)
            msg['Subject'] = f'New member in {group_name}'
            msg['From'] = EMAIL_SENDER
            
            try:
                with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT, timeout=SMTP_TIMEOUT) as server:
                    server.login(EMAIL_SENDER, EMAIL_PASSWORD)
                    for member in members:
                        msg['To'] = member[0]
                        server.sendmail(EMAIL_SENDER, [member[0]], msg.as_string())
            except Exception as e:
                print(f"Failed to send notification emails: {str(e)}")
        
        # Update invitation status
        c.execute("UPDATE group_invitations SET status = ? WHERE id = ?",
                 (action, inv_id))
        
        conn.commit()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/leave_group', methods=['POST'])
def leave_group():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    group_id = request.json.get('group_id')
    
    if not group_id:
        return jsonify({'error': 'Group ID is required'}), 400
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        # Get user ID
        c.execute("SELECT id FROM users WHERE username = ?", (username,))
        user_id = c.fetchone()[0]
        
        # Remove from group
        c.execute("DELETE FROM group_members WHERE group_id = ? AND user_id = ?",
                 (group_id, user_id))
        
        # Check if group is now empty
        c.execute("SELECT 1 FROM group_members WHERE group_id = ?", (group_id,))
        if not c.fetchone():
            # Delete group
            c.execute("DELETE FROM groups WHERE id = ?", (group_id,))
            
            # Delete group folder from all disks
            for disk_path in app.config['DISK_PATHS']:
                group_folder = os.path.join(disk_path, f"group_{group_id}")
                if os.path.exists(group_folder):
                    import shutil
                    shutil.rmtree(group_folder)
        
        conn.commit()
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/get_user_groups')
def get_user_groups():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        c.execute("""SELECT g.id, g.name, u.username as creator
                    FROM groups g
                    JOIN group_members gm ON g.id = gm.group_id
                    JOIN users u ON g.created_by = u.id
                    JOIN users mu ON gm.user_id = mu.id
                    WHERE mu.username = ?""", (username,))
        groups = [{'id': row[0], 'name': row[1], 'creator': row[2]} for row in c.fetchall()]
        
        return jsonify({'groups': groups})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/get_group_members/<int:group_id>')
def get_group_members(group_id):
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        # Verify user is in group
        c.execute("""SELECT 1 FROM group_members gm
                    JOIN users u ON gm.user_id = u.id
                    WHERE u.username = ? AND gm.group_id = ?""",
                 (username, group_id))
        if not c.fetchone():
            return jsonify({'error': 'Not a member of this group'}), 403
        
        c.execute("""SELECT u.username, u.email 
                    FROM users u
                    JOIN group_members gm ON u.id = gm.user_id
                    WHERE gm.group_id = ?""", (group_id,))
        members = [{'username': row[0], 'email': row[1]} for row in c.fetchall()]
        
        return jsonify({'members': members})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/get_pending_invitations')
def get_pending_invitations():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        c.execute("""SELECT gi.id, g.name, u.username as inviter
                    FROM group_invitations gi
                    JOIN groups g ON gi.group_id = g.id
                    JOIN users u ON gi.inviter_id = u.id
                    JOIN users invitee ON gi.invitee_id = invitee.id
                    WHERE invitee.username = ? AND gi.status = 'pending'""",
                 (username,))
        invitations = [{'id': row[0], 'group_name': row[1], 'inviter': row[2]} 
                      for row in c.fetchall()]
        
        return jsonify({'invitations': invitations})
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/admin/handle_storage_request', methods=['POST'])
def handle_storage_request():
    if 'username' not in session or session['username'] != 'iit':
        return jsonify({'error': 'Unauthorized'}), 403
    
    data = request.get_json()
    request_id = data.get('request_id')
    action = data.get('action')  # 'approve' or 'deny'
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    # Get the request and user info
    c.execute("""SELECT sr.user_id, u.username 
                FROM storage_requests sr
                JOIN users u ON sr.user_id = u.id
                WHERE sr.id = ? AND sr.status = 'pending'""", (request_id,))
    request_data = c.fetchone()
    
    if not request_data:
        conn.close()
        return jsonify({'error': 'Invalid or already processed request'}), 400
    
    user_id, username = request_data
    
    
    if action == 'approve':
        c.execute("UPDATE users SET storage_limit = storage_limit + ? WHERE id = ?", 
                 (50 * 1024**3, user_id))
    
    c.execute("UPDATE storage_requests SET status = ? WHERE id = ?", (action, request_id))
    conn.commit()
    
    # Get updated info
    c.execute("SELECT storage_used, storage_limit FROM users WHERE id = ?", (user_id,))
    storage_used, storage_limit = c.fetchone()
    conn.close()
    
    # Force refresh user sessions (optional)
    # You could implement a WebSocket or SSE system here for real-time updates
    
    return jsonify({
        'success': True,
        'message': f'Request {action}d',
        'storage_used': storage_used,
        'storage_limit': storage_limit,
        'username': username
    })

# add pending request route:
@app.route('/check_pending_request')
def check_pending_request():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    user_id = get_user_id(session['username'])
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    c.execute("""
        SELECT id FROM storage_requests 
        WHERE user_id = ? AND status = 'pending'
    """, (user_id,))
    
    pending = c.fetchone() is not None
    conn.close()
    
    return jsonify({'pending': pending})

@app.route('/delete', methods=['POST'])
def delete():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    data = request.get_json()
    items = data.get('items', [])
    current_dir = data.get('current_dir', '')
    group_id = data.get('group_id')  # New: optional group ID
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    # Get user ID for ownership checks
    c.execute("SELECT id FROM users WHERE username = ?", (username,))
    user_id = c.fetchone()[0]
    
    # Get current storage used (only for individual files)
    if not group_id:
        c.execute("SELECT storage_used FROM users WHERE username = ?", (username,))
        storage_used = c.fetchone()[0]
    
    total_size_deleted = 0
    errors = []
    
    for item in items:
        # Search for the file across all disks
        found = False
        for disk_path in app.config['DISK_PATHS']:
            if group_id:
                item_path = os.path.join(disk_path, f"group_{group_id}", current_dir, item)
            else:
                item_path = os.path.join(disk_path, username, current_dir, item)
            
            # Security check
            if group_id:
                user_folder = os.path.join(disk_path, f"group_{group_id}")
            else:
                user_folder = os.path.join(disk_path, username)
            
            if not os.path.abspath(item_path).startswith(os.path.abspath(user_folder)):
                continue
            
            if os.path.exists(item_path):
                found = True
                
                # In groups, check ownership before deletion
                if group_id:
                    # In a real implementation, you'd check the database
                    # For this example, we'll assume ownership is stored in filename
                    if item.startswith(f"{username}_") or item.endswith(f"_{username}"):
                        # Owner can delete
                        pass
                    else:
                        errors.append(f"You don't own {item} and cannot delete it")
                        continue
                
                try:
                    if os.path.isdir(item_path):
                        import shutil
                        # Calculate size of directory before deleting
                        dir_size = sum(os.path.getsize(os.path.join(dirpath, filename)) 
                                     for dirpath, dirnames, filenames in os.walk(item_path) 
                                     for filename in filenames)
                        total_size_deleted += dir_size
                        shutil.rmtree(item_path)
                    else:
                        file_size = os.path.getsize(item_path)
                        total_size_deleted += file_size
                        os.remove(item_path)
                    break  # Found and deleted, no need to check other disks
                except Exception as e:
                    errors.append(str(e))
        
        if not found:
            errors.append(f"File not found: {item}")
    
    # Update storage used in database (only for individual files)
    if not group_id:
        try:
            new_storage_used = max(0, storage_used - total_size_deleted)  # Ensure it doesn't go negative
            c.execute("UPDATE users SET storage_used = ? WHERE username = ?", 
                     (new_storage_used, username))
            conn.commit()
        except Exception as e:
            conn.close()
            return jsonify({'error': f'Failed to update storage: {str(e)}'}), 500
    
    conn.close()
    
    if errors:
        return jsonify({
            'success': False,
            'error': 'Some items could not be deleted',
            'details': errors
        }), 207
    
    return jsonify({'success': True})
   
def recalculate_storage(username):
    total_size = 0
    for disk_path in app.config['DISK_PATHS']:
        user_folder = os.path.join(disk_path, username)
        if os.path.exists(user_folder):
            for dirpath, dirnames, filenames in os.walk(user_folder):
                for f in filenames:
                    fp = os.path.join(dirpath, f)
                    total_size += os.path.getsize(fp)
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("UPDATE users SET storage_used = ? WHERE username = ?", (total_size, username))
    conn.commit()
    conn.close()
    
    return total_size
    
# In app.py, add this route:
@app.route('/updates')
def updates():
    def event_stream():
        while True:
            # Check for updates (simplified example)
            time.sleep(5)
            yield f"data: {json.dumps({'update': 'storage'})}\n\n"
    
    return Response(event_stream(), mimetype="text/event-stream")
    
@app.route('/admin/refresh_user_dashboard/<username>')
def refresh_user_dashboard(username):
    # This endpoint can be used to force-clear any caches
    # or trigger updates for specific users
    return jsonify({'success': True})
    
@app.route('/get_storage_info')
def get_storage_info():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session.get('viewing_as', session['username'])
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("SELECT storage_used, storage_limit FROM users WHERE username = ?", (username,))
    storage_data = c.fetchone()
    conn.close()
    
    if not storage_data:
        return jsonify({'error': 'User not found'}), 404
    
    return jsonify({
        'storage_used': storage_data[0],
        'storage_limit': storage_data[1],
        'storage_used_human': humanize.naturalsize(storage_data[0]),
        'storage_limit_human': humanize.naturalsize(storage_data[1])
    })

@app.route('/get_files_by_type/<file_type>')
def get_files_by_type(file_type):
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session.get('viewing_as', session['username'])
    current_dir = request.args.get('current_dir', '')
    
    files = get_user_files_by_type(username, file_type if file_type != 'all' else None)
    
    # Filter by current directory if specified
    if current_dir:
        files = [f for f in files if f['path'].startswith(current_dir)]
    
    return jsonify({'files': files})

@app.route('/admin/disk_usage')
def admin_disk_usage():
    if 'username' not in session or session['username'] != 'iit':
        return jsonify({'error': 'Unauthorized'}), 403
    
    disk_manager.update_disk_usage()
    return jsonify(disk_manager.disk_usage)

@app.route('/create_folder', methods=['POST'])
def create_folder():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    folder_name = request.form.get('folder_name')
    current_dir = request.form.get('current_dir', '')
    
    if not folder_name:
        return jsonify({'error': 'Folder name is required'}), 400
    
    # Get user folder on the appropriate disk
    user_folder = disk_manager.get_user_folder(username)
    full_path = os.path.join(user_folder, current_dir, folder_name)
    
    # Security check
    if not os.path.abspath(full_path).startswith(os.path.abspath(user_folder)):
        return jsonify({'error': 'Invalid path'}), 403
    
    try:
        os.makedirs(full_path, exist_ok=False)
        return jsonify({
            'success': True,
            'folder': {
                'name': folder_name,
                'path': os.path.join(current_dir, folder_name) if current_dir else folder_name
            }
        })
    except FileExistsError:
        return jsonify({'error': 'Folder already exists'}), 400
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/rename', methods=['POST'])
def rename():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    data = request.get_json()
    old_name = data.get('old_name')
    new_name = data.get('new_name')
    current_dir = data.get('current_dir', '')
    group_id = data.get('group_id')  # New: optional group ID
    
    if not old_name or not new_name:
        return jsonify({'error': 'Both old and new names are required'}), 400
    
    # Find the file across all disks
    if group_id:
        old_path = disk_manager.find_file(f"group_{group_id}", os.path.join(current_dir, old_name))
    else:
        old_path = disk_manager.find_file(username, os.path.join(current_dir, old_name))
    
    if not old_path:
        return jsonify({'error': 'File not found'}), 404
    
    # Security check
    if group_id:
        user_folder = os.path.join(os.path.dirname(os.path.dirname(old_path)), f"group_{group_id}")
    else:
        user_folder = os.path.join(os.path.dirname(os.path.dirname(old_path)), username)
    
    if not os.path.abspath(old_path).startswith(os.path.abspath(user_folder)):
        return jsonify({'error': 'Invalid path'}), 403
    
    # In groups, check ownership before renaming
    if group_id:
        # Check file ownership in database (simplified example)
        if not (old_name.startswith(f"{username}_") or old_name.endswith(f"_{username}")):
            return jsonify({'error': 'You can only rename files you own'}), 403
        
        # Preserve ownership marker in new filename
        if old_name.startswith(f"{username}_"):
            new_name = f"{username}_{new_name}"
        elif old_name.endswith(f"_{username}"):
            new_name = f"{new_name}_{username}"
    
    new_path = os.path.join(os.path.dirname(old_path), new_name)
    
    if os.path.exists(new_path):
        return jsonify({'error': 'A file or folder with that name already exists'}), 400
    
    try:
        os.rename(old_path, new_path)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/move', methods=['POST'])
def move():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    data = request.get_json()
    items = data.get('items', [])
    source_dir = data.get('source_dir', '')
    target_dir = data.get('target_dir', '')
    group_id = data.get('group_id')  # New: optional group ID
    
    # Get user ID for ownership checks
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("SELECT id FROM users WHERE username = ?", (username,))
    user_id = c.fetchone()[0]
    conn.close()
    
    moved_items = []
    errors = []
    
    for item in items:
        # Find source path
        if group_id:
            source_path = disk_manager.find_file(f"group_{group_id}", os.path.join(source_dir, item))
        else:
            source_path = disk_manager.find_file(username, os.path.join(source_dir, item))
        
        if not source_path:
            errors.append(f"File not found: {item}")
            continue
        
        # Security check
        if group_id:
            user_folder = os.path.join(os.path.dirname(os.path.dirname(source_path)), f"group_{group_id}")
        else:
            user_folder = os.path.join(os.path.dirname(os.path.dirname(source_path)), username)
        
        if not os.path.abspath(source_path).startswith(os.path.abspath(user_folder)):
            errors.append(f"Security violation with {item}")
            continue
        
        # In groups, check ownership before moving
        if group_id:
            # Check file ownership in database (simplified example)
            if not (item.startswith(f"{username}_") or item.endswith(f"_{username}")):
                errors.append(f"You don't own {item} and cannot move it")
                continue
        
        # Build target path on the same disk as source
        disk_path = os.path.dirname(os.path.dirname(source_path))
        if group_id:
            target_path = os.path.join(disk_path, f"group_{group_id}", target_dir, item)
        else:
            target_path = os.path.join(disk_path, username, target_dir, item)
        
        # Create target directory if it doesn't exist
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        
        # Check if target already exists
        if os.path.exists(target_path):
            errors.append(f'"{item}" already exists in destination')
            continue
        
        try:
            import shutil
            shutil.move(source_path, target_path)
            moved_items.append(item)
        except Exception as e:
            errors.append(str(e))
    
    if errors:
        return jsonify({
            'success': False,
            'error': 'Some items could not be moved',
            'details': errors,
            'moved_items': moved_items
        }), 207
    
    return jsonify({
        'success': True,
        'moved_items': moved_items
    })

@app.route('/download', methods=['POST'])
def download():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    data = request.get_json()
    items = data.get('items', [])
    current_dir = data.get('current_dir', '')
    group_id = data.get('group_id')  # New: optional group ID
    
    if not items:
        return jsonify({'error': 'No items selected'}), 400
    
    download_paths = []
    
    for item in items:
        # Find the file across all disks
        if group_id:
            file_path = disk_manager.find_file(f"group_{group_id}", os.path.join(current_dir, item))
        else:
            file_path = disk_manager.find_file(username, os.path.join(current_dir, item))
        
        if file_path:
            if group_id:
                rel_path = os.path.relpath(file_path, os.path.join(os.path.dirname(os.path.dirname(file_path)), f"group_{group_id}"))
            else:
                rel_path = os.path.relpath(file_path, os.path.join(os.path.dirname(os.path.dirname(file_path)), username))
            
            download_paths.append({
                'name': item,
                'path': rel_path.replace(os.sep, '/'),
                'group_id': group_id
            })
    
    return jsonify({'items': download_paths})

@app.route('/download_file/<path:filepath>')
def download_file(filepath):
    if 'username' not in session:
        return abort(403)
    
    username = session['username']
    filepath = sanitize_path(filepath)
    group_id = request.args.get('group_id')  # New: optional group ID
    
    # Find the file across all disks
    if group_id:
        full_path = disk_manager.find_file(f"group_{group_id}", filepath)
    else:
        full_path = disk_manager.find_file(username, filepath)
    
    if not full_path:
        return abort(404)
    
    # Security check
    if group_id:
        user_folder = os.path.join(os.path.dirname(os.path.dirname(full_path)), f"group_{group_id}")
    else:
        user_folder = os.path.join(os.path.dirname(os.path.dirname(full_path)), username)
    
    if not os.path.abspath(full_path).startswith(os.path.abspath(user_folder)):
        return abort(403)
    
    return send_from_directory(os.path.dirname(full_path), os.path.basename(filepath), as_attachment=True)
    
@app.route('/group/<int:group_id>/files')
def group_files(group_id):
    if 'username' not in session:
        return redirect(url_for('login'))
    
    username = session['username']
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    # Verify user is member of the group
    c.execute("""SELECT 1 FROM group_members gm
                JOIN users u ON gm.user_id = u.id
                WHERE u.username = ? AND gm.group_id = ?""",
             (username, group_id))
    if not c.fetchone():
        conn.close()
        return abort(403)
    
    # Get group name
    c.execute("SELECT name FROM groups WHERE id = ?", (group_id,))
    group_name = c.fetchone()[0]
    conn.close()
    
    current_dir = request.args.get('dir', '')
    files = get_group_files(group_id, current_dir)
    
    return render_template('dashboard.html',
                         username=username,
                         files=files,
                         current_dir=current_dir,
                         group_name=group_name,
                         current_group=group_id,
                         is_group_view=True)

@app.route('/group/<int:group_id>/files')
def get_group_files(group_id):
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    current_dir = request.args.get('dir', '')
    
    # Verify user is member of the group
    if not verify_group_membership(get_user_id(username), group_id):
        return jsonify({'error': 'Not a member of this group'}), 403
    
    # Get group name
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("SELECT name FROM groups WHERE id = ?", (group_id,))
    group_name = c.fetchone()[0]
    conn.close()
    
    # Get files and directories
    files = []
    dirs = []
    
    for disk_path in app.config['DISK_PATHS']:
        group_folder = os.path.join(disk_path, f"group_{group_id}")
        full_path = os.path.join(group_folder, current_dir)
        
        if os.path.exists(full_path):
            for item in sorted(os.listdir(full_path)):
                item_path = os.path.join(full_path, item)
                if os.path.isdir(item_path):
                    dirs.append({
                        'name': item,
                        'path': os.path.join(current_dir, item) if current_dir else item
                    })
                else:
                    # Parse owner from filename
                    owner = None
                    if '_' in item:
                        parts = item.split('_')
                        if len(parts[0]) > 3:  # Minimum username length
                            owner = parts[0]
                        elif len(parts[-1]) > 3:
                            owner = parts[-1]
                    
                    files.append({
                        'name': item,
                        'path': os.path.join(current_dir, item) if current_dir else item,
                        'size': humanize.naturalsize(os.path.getsize(item_path)),
                        'modified': datetime.fromtimestamp(os.path.getmtime(item_path)).strftime('%Y-%m-%d %H:%M:%S'),
                        'owner': owner
                    })
    
    return jsonify({
        'files': files,
        'dirs': dirs,
        'group_name': group_name
    })

@app.route('/group/<int:group_id>/download/<path:filepath>')
def download_group_file(group_id, filepath):
    if 'username' not in session:
        return abort(403)
    
    username = session['username']
    filepath = sanitize_path(filepath)
    
    # Verify user is member of the group
    if not verify_group_membership(get_user_id(username), group_id):
        return abort(403)
    
    # Find the file across all disks
    full_path = disk_manager.find_file(f"group_{group_id}", filepath)
    if not full_path:
        return abort(404)
    
    return send_from_directory(os.path.dirname(full_path), os.path.basename(filepath), as_attachment=True)
    
@app.route('/group/<int:group_id>/preview/<path:filepath>')
def preview_group_file(group_id, filepath):
    if 'username' not in session:
        return abort(403)
    
    username = session['username']
    filepath = sanitize_path(filepath)
    
    # Verify user is member of the group
    if not verify_group_membership(get_user_id(username), group_id):
        return abort(403)
    
    # Find the file across all disks
    full_path = disk_manager.find_file(f"group_{group_id}", filepath)
    if not full_path:
        return abort(404)
    
    # Same preview logic as individual files
    return preview_file_implementation(full_path)
    
        
@app.route('/admin/download_user_zip', methods=['POST'])
def admin_download_user_zip():
    if 'username' not in session or session['username'] != 'iit':
        return jsonify({'error': 'Unauthorized'}), 403
    
    if 'viewing_as' not in session:
        return jsonify({'error': 'No user selected'}), 400
    
    username = session['viewing_as']
    data = request.get_json()
    items = data.get('items', [])
    current_dir = data.get('current_dir', '')
    
    if not items:
        return jsonify({'error': 'No items selected'}), 400
    
    # Create in-memory zip file
    memory_file = io.BytesIO()
    with zipfile.ZipFile(memory_file, 'w', zipfile.ZIP_DEFLATED) as zf:
        for item in items:
            # Find the file across all disks
            file_path = disk_manager.find_file(username, os.path.join(current_dir, item))
            if file_path:
                # Security check
                user_folder = disk_manager.get_user_folder(username)
                if not os.path.abspath(file_path).startswith(os.path.abspath(user_folder)):
                    continue
                
                # Add file to zip with relative path
                arcname = os.path.relpath(file_path, user_folder)
                if os.path.isdir(file_path):
                    for root, dirs, files in os.walk(file_path):
                        for file in files:
                            file_path = os.path.join(root, file)
                            rel_path = os.path.relpath(file_path, user_folder)
                            zf.write(file_path, rel_path)
                else:
                    zf.write(file_path, arcname)
    
    memory_file.seek(0)
    return send_file(
        memory_file,
        mimetype='application/zip',
        as_attachment=True,
        download_name=f'{username}_files.zip'
    )

@app.route('/preview/<path:filepath>')
def preview_file(filepath):
    if 'username' not in session:
        return abort(403)
    
    username = session['username']
    filepath = sanitize_path(filepath)
    
    # Search for the file in all disk paths
    for disk_path in app.config['DISK_PATHS']:
        user_folder = os.path.join(disk_path, username)
        full_path = os.path.join(user_folder, filepath)
    
    # Security check
    if not os.path.abspath(full_path).startswith(os.path.abspath(user_folder)):
        return abort(403)
    
    if not os.path.exists(full_path):
        return abort(404)
    
    # Get file extension
    _, ext = os.path.splitext(full_path)
    ext = ext.lower()
    
    # Define supported preview types
    text_types = ['.txt', '.csv', '.json', '.xml', '.html', '.css', '.js', '.py', '.java', '.c', '.cpp', '.h', '.sh']
    image_types = ['.jpg', '.jpeg', '.png', '.gif', '.bmp', '.svg']
    document_types = ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx']
    audio_types = ['.mp3', '.wav', '.ogg', '.m4a']
    video_types = ['.mp4', '.webm', '.mov', '.avi', '.mkv']
    archive_types = ['.zip', '.rar', '.tar', '.gz']
    
    try:
        if ext in text_types:
            # Read text files
            with open(full_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
            return render_template('preview_text.html', 
                                content=content, 
                                filename=os.path.basename(filepath),
                               mimetype='text/html')
        
        elif ext in image_types:
            # Serve image files directly
            return send_from_directory(user_folder, filepath)
            
        elif ext in document_types:
            # Use Google Docs Viewer for document previews
            file_url = url_for('download_file', filepath=filepath, _external=True)
            viewer_url = f"https://docs.google.com/viewer?url={file_url}&embedded=true"
            return render_template('preview_doc.html', 
                                viewer_url=viewer_url,
                                filename=os.path.basename(filepath))
        
        elif ext in audio_types:
            # Create HTML5 audio player
            return render_template('preview_audio.html',
                                file_url=url_for('download_file', filepath=filepath),
                                filename=os.path.basename(filepath))
        
        elif ext in video_types:
            # Create HTML5 video player
            return render_template('preview_video.html',
                                file_url=url_for('download_file', filepath=filepath),
                                filename=os.path.basename(filepath))
        
        elif ext in archive_types:
            # Show archive contents
            try:
                if ext == '.zip':
                    with zipfile.ZipFile(full_path) as z:
                        files = z.namelist()
                else:
                    files = ["Content preview not available for this archive type"]
                return render_template('preview_archive.html',
                                    files=files,
                                    filename=os.path.basename(filepath))
            except:
                return render_template('preview_unsupported.html',
                                    filename=os.path.basename(filepath))
        
        else:
            # Try to detect if it's a text file
            try:
                with open(full_path, 'r', encoding='utf-8', errors='replace') as f:
                    content = f.read(1024)  # Only read first KB to check
                # If no decoding errors, treat as text
                with open(full_path, 'r', encoding='utf-8', errors='replace') as f:
                    content = f.read()
                return render_template('preview_text.html', 
                                    content=content, 
                                    filename=os.path.basename(filepath),
                                   mimetype='text/html')
            except:
                return render_template('preview_unsupported.html',
                                    filename=os.path.basename(filepath))
    
    except Exception as e:
        app.logger.error(f"Error previewing file {filepath}: {str(e)}")
        return render_template('preview_error.html',
                            error=str(e),
                            filename=os.path.basename(filepath))

# modify the admin_delete_user route:
@app.route('/admin/delete_user', methods=['POST'])
def admin_delete_user():
    if 'username' not in session or session['username'] != 'iit':
        return jsonify({'error': 'Unauthorized'}), 403
    
    data = request.get_json()
    user_id = data.get('user_id')
    username = data.get('username')
    
    if not user_id or not username:
        return jsonify({'error': 'User ID and username are required'}), 400
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    
    try:
        # Invalidate all sessions for this user
        all_sessions = session_cache.get('active_sessions') or {}
        for sid, session_data in list(all_sessions.items()):
            if session_data.get('username') == username:
                session_cache.delete(sid)
                del all_sessions[sid]
        
        session_cache.set('active_sessions', all_sessions)
        
        # Delete user data
        c.execute("DELETE FROM users WHERE id = ?", (user_id,))
        c.execute("DELETE FROM logs WHERE user_id = ?", (user_id,))
        c.execute("DELETE FROM storage_requests WHERE user_id = ?", (user_id,))
        
        # Delete user files from all disks
        for disk_path in app.config['DISK_PATHS']:
            user_folder = os.path.join(disk_path, username)
            if os.path.exists(user_folder):
                import shutil
                shutil.rmtree(user_folder)
        
        conn.commit()
        return jsonify({'success': True})
    except Exception as e:
        conn.rollback()
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()
        
@app.before_request
def check_user_active():
    if 'username' in session:
        conn = sqlite3.connect('database.db')
        c = conn.cursor()
        c.execute("SELECT id FROM users WHERE username = ?", (session['username'],))
        if not c.fetchone():
            # User doesn't exist anymore, force logout
            session.clear()
            return redirect(url_for('login'))
        conn.close()
        
@app.route('/get_subdirectories/<path:subpath>')
def get_subdirectories_api(subpath):
    # Determine which user's files we're accessing
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    # Check if superuser is viewing another user's files
    requested_username = request.args.get('username', session['username'])
    
    # Verify permissions
    if session['username'] != 'iit' and requested_username != session['username']:
        return jsonify({'error': 'Unauthorized'}), 403
    
    try:
        # Handle root path case
        if subpath.lower() in ['root', 'home']:
            subpath = ''
        
        # Decode path components
        decoded_path = subpath.replace('%2F', '/').replace('%20', ' ')
        
        # Security check - prevent directory traversal
        if '..' in decoded_path or decoded_path.startswith('/'):
            return jsonify({'error': 'Invalid path'}), 400
        
        # Search for the path across all disks
        full_path = None
        for disk_path in app.config['DISK_PATHS']:
            user_folder = os.path.join(disk_path, requested_username)
            test_path = os.path.join(user_folder, decoded_path) if decoded_path else user_folder
            if os.path.exists(test_path):
                full_path = test_path
                break
        
        if not full_path:
            return jsonify({'subdirs': []})
        
        # Get all subdirectories
        subdirs = []
        for item in sorted(os.listdir(full_path)):
            item_path = os.path.join(full_path, item)
            if os.path.isdir(item_path):
                rel_path = os.path.join(decoded_path, item) if decoded_path else item
                rel_path = rel_path.replace(os.sep, '/')
                subdirs.append({
                    'name': item,
                    'path': rel_path
                })
        
        return jsonify({
            'subdirs': subdirs,
            'current_path': decoded_path or 'Home'
        })
        
    except Exception as e:
        print(f"Error getting subdirectories: {str(e)}")
        return jsonify({
            'error': str(e),
            'message': 'Failed to load directory contents'
        }), 500

@app.route('/get_folder_tree')
def get_folder_tree():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    
    def build_tree(path):
        tree = []
        for item in os.listdir(path):
            item_path = os.path.join(path, item)
            if os.path.isdir(item_path):
                rel_path = os.path.relpath(item_path, disk_manager.get_user_folder(username))
                tree.append({
                    'name': item,
                    'path': rel_path,
                    'children': build_tree(item_path)
                })
        return tree
    
    # Start building tree from all user folders across disks
    trees = []
    for disk_path in app.config['DISK_PATHS']:
        user_folder = os.path.join(disk_path, username)
        if os.path.exists(user_folder):
            trees.extend(build_tree(user_folder))
    
    return jsonify({'tree': trees})

@app.route('/download_zip', methods=['POST'])
def download_zip():
    if 'username' not in session:
        return jsonify({'error': 'Not authenticated'}), 401
    
    username = session['username']
    data = request.get_json()
    items = data.get('items', [])
    current_dir = data.get('current_dir', '')
    
    if not items:
        return jsonify({'error': 'No items selected'}), 400
    
    # Create in-memory zip file
    memory_file = io.BytesIO()
    with zipfile.ZipFile(memory_file, 'w', zipfile.ZIP_DEFLATED) as zf:
        for item in items:
            # Find the file across all disks
            file_path = disk_manager.find_file(username, os.path.join(current_dir, item))
            if file_path:
                # Security check
                user_folder = disk_manager.get_user_folder(username)
                if not os.path.abspath(file_path).startswith(os.path.abspath(user_folder)):
                    continue
                
                # Add file to zip with relative path
                arcname = os.path.relpath(file_path, user_folder)
                zf.write(file_path, arcname)
    
    memory_file.seek(0)
    return send_file(
        memory_file,
        mimetype='application/zip',
        as_attachment=True,
        download_name=f'{username}_files.zip'
    )

@app.route('/admin/view_user_files/<username>')
def view_user_files(username):
    if 'username' not in session or session['username'] != 'iit':
        return abort(403)
    
    # Store the viewed user in session
    session['viewing_as'] = username
    return redirect(url_for('dashboard'))

@app.route('/admin/download_user_file/<path:filepath>')
def download_user_file(filepath):
    if 'username' not in session or session['username'] != 'iit':
        return abort(403)
    
    if 'viewing_as' not in session:
        return abort(403)
    
    username = session['viewing_as']
    filepath = sanitize_path(filepath)
    
    # Find the file across all disks
    full_path = disk_manager.find_file(username, filepath)
    if not full_path:
        return abort(404)
    
    # Security check
    user_folder = disk_manager.get_user_folder(username)
    if not os.path.abspath(full_path).startswith(os.path.abspath(user_folder)):
        return abort(403)
    
    return send_from_directory(os.path.dirname(full_path), os.path.basename(filepath), as_attachment=True)

@app.route('/forgot_credentials')
def forgot_credentials():
    return render_template('forgot_credentials.html')

@app.route('/recover_credentials', methods=['POST'])
def recover_credentials():
    email = request.form.get('email')
    otp = request.form.get('otp')
    
    if not email or not otp:
        return render_template('forgot_credentials.html', error="Email and verification code are required")
    
    # Verify OTP first
    verify_response = verify_otp(email, otp, 'recovery')
    if not verify_response.get('success'):
        return render_template('forgot_credentials.html', error=verify_response.get('error', 'OTP verification failed'))
    
    conn = sqlite3.connect('database.db')
    c = conn.cursor()
    c.execute("SELECT username, password FROM users WHERE email = ?", (email,))
    user = c.fetchone()
    conn.close()
    
    if user:
        return render_template('forgot_credentials.html', 
                             show_modal=True,
                             username=user[0],
                             password=user[1])
    else:
        return render_template('forgot_credentials.html', error="No account found with this email")

@app.route('/admin/preview_user_file/<path:filepath>')
def preview_user_file(filepath):
    if 'username' not in session or session['username'] != 'iit':
        return abort(403)
    
    if 'viewing_as' not in session:
        return abort(403)
    
    username = session['viewing_as']
    filepath = sanitize_path(filepath)
    
    # Find the file across all disks
    full_path = disk_manager.find_file(username, filepath)
    if not full_path:
        return abort(404)
    
    # Security check
    user_folder = disk_manager.get_user_folder(username)
    if not os.path.abspath(full_path).startswith(os.path.abspath(user_folder)):
        return abort(403)
    
    # Only allow preview of certain file types
    previewable_extensions = ['.txt', '.pdf', '.jpg', '.jpeg', '.png', '.gif']
    if not any(full_path.lower().endswith(ext) for ext in previewable_extensions):
        return abort(400, description="File type not supported for preview")
    
    return send_from_directory(os.path.dirname(full_path), os.path.basename(filepath))


if __name__ == '__main__':
    # Create user_files directories in all disk paths
    for disk_path in app.config['DISK_PATHS']:
        os.makedirs(disk_path, exist_ok=True)
    app.run(port=3000, debug=True)
