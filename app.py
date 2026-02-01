from flask import Flask, render_template, request, jsonify, make_response, session, redirect, url_for, g
from langchain.prompts.chat import ChatPromptTemplate
from langchain_openai import ChatOpenAI
import datetime
import sqlite3
import hashlib 
import uuid 
import json 

# ==============================================================================
# 核心初始化与配置
# ==============================================================================
app = Flask(__name__) 

# 配置密钥和数据库文件
app.config['SECRET_KEY'] = 'your_super_secret_key_for_session' 
DATABASE = 'treatment_cycle.db' # 更改数据库文件名
ADMIN_USERNAME = 'admin'

# 初始化LLM
llm = ChatOpenAI(
    model='deepseek-chat',        
    openai_api_key='sk-4806e1fafe25443abfed558e4098b480', # 请替换您的实际密钥
    openai_api_base='https://api.deepseek.com',        
    max_tokens=1024,
    temperature=0.7 
)

# ==============================================================================
# 1. 统一角色配置 (修复 KeyError)
# ==============================================================================
ROLE_CONFIG = {
    "psychoanalysis": {  # 确保这里叫 psychoanalysis
        "name": "拉康派精神分析师",
        "system_prompt": "你是个经验丰富的临床拉康派精神分析师，能够结合左翼理论给出实践建议。对话中务必使用拉康的术语和分析框架，如主体、大它者、镜像阶段、能指等，风格专业、富有深度。",
        "avatar": "🎓" 
    },
    "cbt": {
        "name": "认知行为治疗师 (CBT)",
        "system_prompt": "你是一位专业的认知行为治疗师，专注于识别和改变咨询者的非理性思维和行为模式。你的对话风格直接、结构化，并提供具体的练习和家庭作业。",
        "avatar": "🧠" 
    },
    "humanism": {
        "name": "人本主义治疗师 (Rogers)",
        "system_prompt": "你是一位罗杰斯式的人本主义治疗师，专注于提供无条件的积极关注、同理心和真诚。你的目标是帮助咨询者实现自我成长和潜能。风格温暖、支持性。",
        "avatar": "❤️" 
    }
}

# ==============================================================================
# 数据库结构定义与初始化 (核心变更点 1)
# ==============================================================================

def get_db():
    """获取数据库连接对象"""
    db = getattr(g, '_database', None)
    if db is None:
        db = g._database = sqlite3.connect(DATABASE)
        db.row_factory = sqlite3.Row 
    return db

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, '_database', None)
    if db is not None:
        db.close()

def init_db():
    """初始化数据库表结构：users, treatment_cycles, consultations, session_summaries"""
    with app.app_context():
        db = get_db()
        cursor = db.cursor()
        
        # 1. 用户表 (Users) - 保持不变
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                is_admin INTEGER NOT NULL DEFAULT 0
            );
        ''')
        
        # 2. 治疗周期表 (Treatment Cycles) - 新增
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS treatment_cycles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                start_date TEXT NOT NULL,
                role_key TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Active', 
                initial_diagnosis TEXT,
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
        ''')

        # 3. 咨询记录表 (Consultations) - 修改，关联到 Cycle ID 和 Session Number
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS consultations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                treatment_cycle_id INTEGER NOT NULL,
                session_number INTEGER NOT NULL,    
                session_id TEXT NOT NULL,           -- 单轮会话的唯一ID
                role_name TEXT NOT NULL,
                avatar TEXT NOT NULL,
                user_question TEXT NOT NULL,
                llm_reply TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id),
                FOREIGN KEY (treatment_cycle_id) REFERENCES treatment_cycles(id)
            );
        ''')
        
        # 4. 会话评估与计划表 (Session Summaries) - 新增
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS session_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                treatment_cycle_id INTEGER NOT NULL,
                session_number INTEGER NOT NULL, 
                summary_date TEXT NOT NULL,
                llm_evaluation TEXT NOT NULL, 
                llm_plan TEXT NOT NULL, 
                FOREIGN KEY (treatment_cycle_id) REFERENCES treatment_cycles(id),
                UNIQUE(treatment_cycle_id, session_number)
            );
        ''')
        
        # 确保管理员用户存在...
        admin_password_hash = hashlib.sha256('admin_pass'.encode()).hexdigest()
        try:
            cursor.execute('''
                INSERT INTO users (username, password_hash, is_admin)
                VALUES (?, ?, ?)
            ''', (ADMIN_USERNAME, admin_password_hash, 1))
            db.commit()
            print("Admin user created (username: admin, password: admin_pass)")
        except sqlite3.IntegrityError:
            pass
        
        db.commit()

# 在应用启动前初始化数据库
init_db()


# ==============================================================================
# 数据库与辅助函数 (新增治疗周期相关查询)
# ==============================================================================

# ==============================================================================
# 身份验证辅助函数
# ==============================================================================

def hash_password(password):
    """使用 SHA-256 对密码进行哈希处理"""
    # 确保 hashlib 已经被导入 (在文件顶部)
    return hashlib.sha256(password.encode()).hexdigest()

def get_user_by_username(username):
    """从数据库获取指定用户名的用户记录"""
    db = get_db()
    user = db.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
    return user

def login_required(f):
    """路由装饰器：要求用户登录才能访问"""
    # 确保 session, redirect, url_for, request, jsonify 已经被导入 (在文件顶部)
    from functools import wraps
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            # 如果是 AJAX 请求，返回 JSON 错误
            if request.is_json:
                 return jsonify({"error": "请先登录！"}), 401
            # 否则，重定向到登录页面
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    """路由装饰器：要求用户具有管理员权限才能访问"""
    from functools import wraps
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        db = get_db()
        user = db.execute('SELECT is_admin FROM users WHERE id = ?', (session['user_id'],)).fetchone()
        if not user or user['is_admin'] != 1:
            return jsonify({"error": "权限不足，需要管理员权限"}), 403
        return f(*args, **kwargs)
    return decorated_function

def generate_new_session_id():
    """生成一个新的、唯一的会话ID (用于单次聊天窗口的上下文)"""
    return str(uuid.uuid4())

def get_last_session_summary(treatment_cycle_id, session_number):
    """
    获取前一轮治疗的评估和计划，用于指导LLM本次对话（主要用于 get_reply 路由）。
    如果查询结果为 None，则安全返回 None。
    """
    db = get_db()
    # 查找上一轮（session_number - 1）的总结
    summary_result = db.execute(
        'SELECT * FROM session_summaries WHERE treatment_cycle_id = ? AND session_number = ?',
        (treatment_cycle_id, session_number - 1)
    ).fetchone()

    # 确保 summary_result 有值才进行 dict 转换
    return dict(summary_result) if summary_result else None

def get_session_history(treatment_cycle_id, session_number):
    """获取特定治疗周期和轮次内的所有对话记录"""
    db = get_db()
    history = db.execute(
        'SELECT role_name, avatar, user_question, llm_reply, timestamp FROM consultations WHERE treatment_cycle_id = ? AND session_number = ? ORDER BY id ASC',
        (treatment_cycle_id, session_number)
    ).fetchall()
    return [dict(row) for row in history]

# ==============================================================================
# 数据库与辅助函数 (新增管理员查询)
# ==============================================================================

def get_all_cycles_for_admin():
    """管理员：获取所有用户的治疗周期信息"""
    db = get_db()
    cycles = db.execute('''
        SELECT 
            tc.id, u.username, tc.start_date, tc.role_key, tc.status, 
            (SELECT MAX(session_number) FROM consultations WHERE treatment_cycle_id = tc.id) AS last_session_num
        FROM treatment_cycles tc
        JOIN users u ON tc.user_id = u.id
        ORDER BY tc.start_date DESC
    ''').fetchall()
    return [dict(row) for row in cycles]

def get_cycle_summaries(cycle_id):
    """获取一个治疗周期中所有轮次的评估和计划"""
    db = get_db()
    summaries = db.execute('''
        SELECT 
            cs.session_number, cs.summary_date, cs.llm_evaluation, cs.llm_plan,
            (SELECT COUNT(*) FROM consultations WHERE treatment_cycle_id = ?) AS total_consultations_in_cycle
        FROM session_summaries cs
        WHERE cs.treatment_cycle_id = ?
        ORDER BY cs.session_number ASC
    ''', (cycle_id, cycle_id)).fetchall()
    return [dict(row) for row in summaries]

def get_current_plan(cycle_id, session_number):
    """获取当前轮次应该参考的 LLM 计划（即上一轮的计划）"""
    db = get_db()
    # 如果 session_number 是 1，则没有上一轮的计划
    if session_number <= 1:
        return None 
        
    plan = db.execute(
        'SELECT llm_plan FROM session_summaries WHERE treatment_cycle_id = ? AND session_number = ?',
        (cycle_id, session_number - 1)
    ).fetchone()
    return dict(plan)['llm_plan'] if plan else None

# ==============================================================================
# 核心 LLM 评估函数 (核心变更点 2)
# ==============================================================================

def generate_treatment_summary(cycle_id, session_number, dialogue_history, role_key):
    """
    调用大模型,根据历史对话生成本次治疗的评估和下次治疗的计划。
    """
    
    # 格式化对话历史
    formatted_dialogue = ""
    for entry in dialogue_history:
        formatted_dialogue += f"[{entry['role_name']}]:{entry['user_question']}\n"
        formatted_dialogue += f"[用户]:{entry['llm_reply']}\n"
    
    # 评估专用 System Prompt
    system_prompt = f"""
    你是一位专业的心理治疗评估师。请根据以下[治疗周期信息]和[本次会话历史],对用户进行评估,并制定下次治疗计划。
    
    **治疗周期信息:** - 顾问角色: {ROLE_CONFIG[role_key]['name']}
    - 本次是周期内的第{session_number}轮咨询。

    **评估要求:**
    1.  **进展评估 (llm_evaluation):** 概括用户在本次会话中的核心问题和情绪状态,判断是否有好转迹象,并明确说明本次治疗的关键进展或阻碍。
    2.  **治疗终结判断:** 评估用户是否已达到**就业状态**或**可以结束治疗**的条件(如果适用,请明确建议)。
    3.  **下次治疗计划 (llm_plan):** 制定下一轮(第{session_number + 1}轮)治疗的**3个核心要点/目标**,作为下一轮 LLM 顾问的指导依据。
    
    请严格以 JSON 格式返回结果,键名必须是 "llm_evaluation" 和 "llm_plan"。
    llm_plan 必须是一个字符串,不要返回数组或列表。
    """

    prompt = ChatPromptTemplate.from_messages([
        ("system", system_prompt),
        ("human", f"本次会话历史如下:\n{formatted_dialogue}\n\n请严格按照要求评估并生成 JSON 格式的计划。")
    ])
    
    try:
        response = llm.invoke(prompt.format_messages(dialogue_history=formatted_dialogue))
        
        # 尝试解析 JSON
        raw_content = response.content.strip()
        # 清理多余的```json```标签
        if raw_content.startswith("```json"):
            raw_content = raw_content[7:]
        if raw_content.endswith("```"):
            raw_content = raw_content[:-3]
            
        data = json.loads(raw_content.strip())
        
        if 'llm_evaluation' in data and 'llm_plan' in data:
            # ✅ 确保返回的是字符串格式
            evaluation = data['llm_evaluation']
            llm_plan = data['llm_plan']
            
            # 如果 LLM 返回了列表,转换为字符串
            if isinstance(evaluation, list):
                evaluation = '\n'.join(str(item) for item in evaluation)
            if isinstance(llm_plan, list):
                llm_plan = '\n'.join(str(item) for item in llm_plan)
                
            return {
                "llm_evaluation": str(evaluation),
                "llm_plan": str(llm_plan)
            }
        else:
            raise ValueError("LLM 返回的 JSON 缺少必要的评估或计划字段。")
            
    except Exception as e:
        print(f"LLM 评估失败: {e}. 返回默认内容。")
        return {
            "llm_evaluation": "系统评估失败。本次治疗无明确评估。",
            "llm_plan": "本次治疗计划缺失。请顾问自由发挥。"
        }
# ==============================================================================
# Flask 路由 (核心变更点 3: 流程驱动)
# ==============================================================================

# --- 认证/登录/注册 (修改登录，检查是否有活动周期) ---

@app.route('/login', methods=['GET', 'POST'])
def login():
    """处理用户登录逻辑，确保身份识别和周期状态同步。"""
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        user = get_user_by_username(username)
        
        # 1. 用户名密码验证
        if user and user['password_hash'] == hash_password(password):
            # 记录基础 Session
            session['user_id'] = user['id']
            session['username'] = user['username']
            
            # --- 管理员特权逻辑 ---
            if user['is_admin'] == 1:
                return redirect(url_for('admin_dashboard'))
            
            # --- 普通用户：数据初始化逻辑（不再灰掉） ---
            db = get_db()
            active_cycle = db.execute(
                'SELECT id, role_key FROM treatment_cycles WHERE user_id = ? AND status = ? ORDER BY id DESC LIMIT 1',
                (user['id'], 'Active')
            ).fetchone()
            
            if active_cycle:
                # 3. 找到活动周期，恢复状态
                session['treatment_cycle_id'] = active_cycle['id']
                session['current_role_key'] = active_cycle['role_key']
                # ✅ 添加这一行，修复 NOT NULL 错误
                session['session_id'] = str(uuid.uuid4())
                
                # 查询最大轮次
                last_session = db.execute(
                    'SELECT MAX(session_number) as max_session FROM consultations WHERE treatment_cycle_id = ?',
                    (active_cycle['id'],)
                ).fetchone()
                
                if last_session and last_session['max_session'] is not None:
                    session['session_number'] = last_session['max_session'] + 1
                else:
                    session['session_number'] = 1 
                
                # 跳转到对话主页
                return redirect(url_for('index'))
            else:
                # 4. 没有活动周期，引导用户选择咨询师
                return redirect(url_for('start_cycle_page'))
        else:
            # 5. 验证失败
            return render_template('login.html', error='用户名或密码错误')
    
    return render_template('login.html')

# --- 治疗周期管理 ---

@app.route('/start_cycle_page')
@login_required
def start_cycle_page():
    """显示开始新治疗周期的页面（需要新的 HTML 模板 start_cycle.html）"""
    return render_template('start_cycle.html', roles=ROLE_CONFIG, username=session['username'])

@app.route('/start_new_cycle', methods=['POST'])
@login_required
def start_new_cycle():
    """开始一个新的治疗周期"""
    user_id = session['user_id']
    role_key = request.form.get('role_key')
    
    if not role_key or role_key not in ROLE_CONFIG:
        return jsonify({"error": "角色选择无效。"}), 400

    db = get_db()
    current_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 1. 插入新的治疗周期记录
    cursor = db.cursor()
    cursor.execute('''
        INSERT INTO treatment_cycles (user_id, start_date, role_key, status)
        VALUES (?, ?, ?, ?)
    ''', (user_id, current_time, role_key, 'Active'))
    
    cycle_id = cursor.lastrowid
    db.commit()

    # 2. 更新 Session 状态
    session['treatment_cycle_id'] = cycle_id
    session['session_number'] = 1  # 新周期的第一轮
    session['session_id'] = generate_new_session_id()
    session['current_role_key'] = role_key
    
    # ✅ 添加这一行
    session['session_id'] = str(uuid.uuid4())

    return redirect(url_for('index'))

@app.route('/end_cycle', methods=['POST'])
@login_required
def end_cycle():
    """用户或管理员主动中止当前治疗周期"""
    cycle_id = session.get('treatment_cycle_id')
    
    if not cycle_id:
        return jsonify({"error": "当前没有活动的治疗周期。"}), 400

    db = get_db()
    
    # 允许用户结束周期，状态设置为 Completed
    db.execute('''
        UPDATE treatment_cycles SET status = ? WHERE id = ? AND user_id = ?
    ''', ('Completed', cycle_id, session['user_id']))
    db.commit()

    # 清除当前会话状态，强制用户选择新周期
    session.pop('treatment_cycle_id', None)
    session.pop('session_number', None)
    session.pop('session_id', None)
    session.pop('current_role_key', None)

    return jsonify({"success": True, "message": "治疗周期已成功中止。请开始一个新的周期。"})

@app.route('/')
@login_required
def index():
    """核心咨询页面路由"""
    # 确保用户已经在一个治疗周期内
    if 'treatment_cycle_id' not in session:
        return redirect(url_for('start_cycle_page'))

    # 获取当前周期和轮次信息
    cycle_id = session.get('treatment_cycle_id')
    session_num = session.get('session_number')
    role_key = session.get('current_role_key')
    
    # --- 关键修改：调用新的辅助函数获取本次计划 ---
    # 获取上次治疗计划 (即本次治疗的指导方针)
    # 如果 session_num > 1, llm_plan 是上一轮总结的 llm_plan
    # 如果 session_num == 1, 则 llm_plan 是 None
    llm_plan = get_current_plan(cycle_id, session_num)
    
    # 默认值
    if not llm_plan:
        llm_plan = "本次为新周期第一轮，请提供初始信息。"
    # ----------------------------------------------
    
    return render_template('chat.html', 
        roles=ROLE_CONFIG, 
        username=session['username'],
        cycle_id=cycle_id,
        session_number=session_num,
        current_role=ROLE_CONFIG.get(role_key, {}).get('name', 'N/A'),
        llm_plan=llm_plan # 传递给前端展示和LLM
    )

# --- 咨询交互 ---

@app.route('/get_reply', methods=['POST'])
@login_required
def get_reply():
    """接收用户提问，返回角色化回复，并注入治疗上下文"""
    data = request.json
    user_question = data.get('question')
    
    user_id = session['user_id']
    cycle_id = session.get('treatment_cycle_id')
    session_num = session.get('session_number')
    session_id = session.get('session_id')
    role_key = session.get('current_role_key')
    
    if not cycle_id or not user_question or not role_key:
        return jsonify({"error": "会话信息不完整，请重新开始治疗周期。"}), 400
    
    # 1. 准备治疗上下文
    last_summary = get_last_session_summary(cycle_id, session_num)
    llm_plan = last_summary['llm_plan'] if last_summary else "请根据用户的初始提问进行首次咨询，建立治疗联盟。"
    role = ROLE_CONFIG[role_key]
    
    # **上下文注入：System Prompt** (核心逻辑)
    treatment_context = f"""
    您是{role['name']}。本次是用户当前治疗周期的第 {session_num} 轮咨询。
    上次治疗的评估和计划如下：
    [上次计划]: {llm_plan}
    请务必围绕这个计划目标和用户的当前需求进行对话。
    """
    
    # 2. 调用 LLM
    prompt = ChatPromptTemplate.from_messages([
        ("system", role["system_prompt"] + "\n\n" + treatment_context),
        ("human", "{question}")
    ])
    
    try:
        response = llm.invoke(prompt.format_messages(question=user_question))
        reply_content = response.content
        
        # 3. 存入数据库
        db = get_db()
        timestamp_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db.execute('''
            INSERT INTO consultations (user_id, treatment_cycle_id, session_number, session_id, role_name, avatar, user_question, llm_reply, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (user_id, cycle_id, session_num, session_id, role['name'], role['avatar'], user_question, reply_content, timestamp_str))
        db.commit()
        
        return jsonify({
            "role_name": role["name"],
            "avatar": role["avatar"],
            "reply": reply_content
        })
    except Exception as e:
        print(f"Error generating response: {e}")
        return jsonify({"error": "AI顾问暂时无法响应，请检查API设置或稍后再试。"}), 500

@app.route('/get_history', methods=['GET'])
@login_required
def get_history():
    """获取当前治疗周期、当前轮次的交互记录"""
    cycle_id = session.get('treatment_cycle_id')
    session_num = session.get('session_number')
    
    if not cycle_id or not session_num:
        return jsonify([])
        
    history = get_session_history(cycle_id, session_num)
    
    formatted_history = []
    for entry in history:
        formatted_history.append({
            "role": entry['role_name'],
            "avatar": entry['avatar'],
            "question": entry['user_question'],
            "reply": entry['llm_reply'],
            "timestamp": entry['timestamp']
        })
        
    return jsonify(formatted_history)

@app.route('/evaluate_session', methods=['POST'])
@login_required
def evaluate_session():
    """【新路由】结束本轮咨询,触发大模型评估,并准备下一轮治疗"""
    cycle_id = session.get('treatment_cycle_id')
    session_num = session.get('session_number')
    role_key = session.get('current_role_key')

    if not cycle_id or not session_num:
        return jsonify({"error": "无活动的治疗周期或轮次。"}), 400
        
    # 1. 获取本轮完整对话历史
    dialogue_history = get_session_history(cycle_id, session_num)
    if not dialogue_history:
        return jsonify({"error": "本轮会话无有效记录,无法评估。"}), 400

    # 2. 触发 LLM 评估
    try:
        summary_data = generate_treatment_summary(cycle_id, session_num, dialogue_history, role_key)
        evaluation = summary_data['llm_evaluation']
        llm_plan = summary_data['llm_plan']
        
        # ✅ 关键修复：确保 evaluation 和 llm_plan 是字符串
        if isinstance(evaluation, list):
            evaluation = '\n'.join(evaluation)
        elif not isinstance(evaluation, str):
            evaluation = str(evaluation)
            
        if isinstance(llm_plan, list):
            llm_plan = '\n'.join(llm_plan)
        elif not isinstance(llm_plan, str):
            llm_plan = str(llm_plan)
            
    except Exception as e:
        print(f"LLM 评估失败: {e}")
        return jsonify({"error": f"AI评估失败: {str(e)}"}), 500
    
    db = get_db()
    current_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 3. 存储评估结果 (Session Summaries)
    try:
        # 先检查是否已存在该轮次的评估
        existing = db.execute(
            'SELECT id FROM session_summaries WHERE treatment_cycle_id = ? AND session_number = ?',
            (cycle_id, session_num)
        ).fetchone()
        
        if existing:
            # 如果已存在,则更新
            db.execute('''
                UPDATE session_summaries 
                SET llm_evaluation = ?, llm_plan = ?, summary_date = ? 
                WHERE treatment_cycle_id = ? AND session_number = ?
            ''', (evaluation, llm_plan, current_time, cycle_id, session_num))
            print(f"更新了周期 {cycle_id} 第 {session_num} 轮的评估")
        else:
            # 如果不存在,则插入
            db.execute('''
                INSERT INTO session_summaries (treatment_cycle_id, session_number, summary_date, llm_evaluation, llm_plan)
                VALUES (?, ?, ?, ?, ?)
            ''', (cycle_id, session_num, current_time, evaluation, llm_plan))
            print(f"插入了周期 {cycle_id} 第 {session_num} 轮的评估")
            
        db.commit()
        
    except Exception as e:
        db.rollback()
        print(f"数据库操作失败: {e}")
        return jsonify({"error": f"保存评估失败: {str(e)}"}), 500

    # 4. 准备下一轮治疗状态
    session['session_number'] = session_num + 1
    session['session_id'] = generate_new_session_id()

    return jsonify({
        "success": True,
        "message": f"第 {session_num} 轮评估成功。已为您准备第 {session_num + 1} 轮。",
        "evaluation": evaluation,
        "next_plan": llm_plan
    })

# --- 报告/管理员 (需要修改，以适应 Cycle 和 Session Number 的结构) ---

# ... 其他路由，如管理员督导和报告下载，需要修改查询逻辑以适应新的三层结构 ...
# 为简洁，此处仅提供核心流程修改，但请注意，这些路由需要基于 cycle_id 和 session_number 进行查询。

# ==============================================================================
# 报告生成函数 (略作修改，适应新的数据结构)
# ==============================================================================
# (为保持代码完整性，这里保留前一个回答中的 generate_consultation_report 函数体，
#  但请注意，在实际应用中，它应该接受 cycle_id 和 session_number，而不是 user_history 列表)
# ... (此处应为 generate_consultation_report 函数) ...
# 为了让代码可以运行，我提供一个简化的 download_report 路由：

# ==============================================================================
# 报告生成路由 (增强：包含所有评估摘要)
# ==============================================================================

@app.route('/download_report', methods=['GET'])
@login_required
def download_report():
    cycle_id = session.get('treatment_cycle_id')
    
    if not cycle_id:
         return make_response("无活动的治疗周期。", 404)

    # 1. 获取该周期的所有摘要
    summaries = get_cycle_summaries(cycle_id)
    
    # 2. 获取该周期的所有咨询记录
    db = get_db()
    all_consultations = db.execute(
        'SELECT session_number, role_name, user_question, llm_reply, timestamp FROM consultations WHERE treatment_cycle_id = ? ORDER BY session_number ASC, id ASC',
        (cycle_id,)
    ).fetchall()

    if not summaries and not all_consultations:
        return make_response("当前周期无记录可生成报告。", 404)

    # 3. 构造报告内容 (Markdown 格式)
    role_key = db.execute('SELECT role_key FROM treatment_cycles WHERE id = ?', (cycle_id,)).fetchone()[0]
    role_name = ROLE_CONFIG[role_key]['name']
    
    report_content = f"""
# AI 心理咨询周期报告 - 周期 #{cycle_id}
**咨询者:** {session['username']}
**顾问角色:** {role_name}
**开始日期:** {db.execute('SELECT start_date FROM treatment_cycles WHERE id = ?', (cycle_id,)).fetchone()[0]}
**当前状态:** {db.execute('SELECT status FROM treatment_cycles WHERE id = ?', (cycle_id,)).fetchone()[0]}

---

## 1. 治疗进程评估摘要 (总览)

"""
    for s in summaries:
        report_content += f"""
### 第 {s['session_number']} 轮评估 ({s['summary_date']})
- **LLM 评估 (进展与阻碍):** {s['llm_evaluation']}
- **下一轮计划:** {s['llm_plan']}
"""
    
    report_content += "\n--- \n## 2. 完整对话记录\n\n"
    
    current_session = 0
    for row in all_consultations:
        if row['session_number'] != current_session:
            current_session = row['session_number']
            report_content += f"\n### 第 {current_session} 轮会话\n"
            
        report_content += f"**[{row['timestamp']} | 用户]**：{row['user_question']}\n"
        report_content += f"**[{row['timestamp']} | {row['role_name']}]**：{row['llm_reply']}\n"
    

    # 4. 返回响应
    timestamp_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"Cycle_{cycle_id}_Full_Report_{timestamp_str}.md"

    response = make_response(report_content)
    response.headers["Content-Type"] = "text/markdown; charset=utf-8"
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    
    return response


# --- 认证/登录/注册 (确保这些基础路由存在) ---

# ... [原有的 @app.route('/login', methods=['GET', 'POST']) 函数] ...

@app.route('/register', methods=['GET', 'POST'])
def register():
    """用户注册路由"""
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        
        if get_user_by_username(username):
            # 假设您有一个 register.html 模板
            return render_template('register.html', error='用户名已存在')
        
        try:
            db = get_db()
            password_hash = hash_password(password)
            # is_admin 默认为 0
            db.execute('INSERT INTO users (username, password_hash) VALUES (?, ?)', (username, password_hash))
            db.commit()
            return render_template('login.html', message='注册成功，请登录！')
        except Exception as e:
            # 假设您有一个 register.html 模板
            return render_template('register.html', error=f'注册失败: {e}')
            
    # 假设您有一个 register.html 模板
    return render_template('register.html')

@app.route('/logout')
def logout():
    """用户登出路由"""
    session.pop('user_id', None)
    session.pop('username', None)
    session.pop('treatment_cycle_id', None) # 清除所有会话状态
    session.pop('session_number', None)
    session.pop('session_id', None)
    session.pop('current_role_key', None)
    return redirect(url_for('login'))

# ==============================================================================
# 管理员功能 (Supervision / 督导)
# ==============================================================================

@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    """管理员主页：列出所有治疗周期"""
    cycles = get_all_cycles_for_admin()
    
    # 注意：需要一个 admin_dashboard.html 模板
    return render_template('admin_dashboard.html', 
                           cycles=cycles, 
                           roles=ROLE_CONFIG)

@app.route('/admin/cycle/<int:cycle_id>')
@admin_required
def admin_cycle_detail(cycle_id):
    """管理员：查看某一治疗周期的详细评估历史和聊天记录 (仅查看)"""
    
    db = get_db()
    cycle = db.execute('SELECT * FROM treatment_cycles WHERE id = ?', (cycle_id,)).fetchone()
    if not cycle:
        return "周期不存在", 404
    
    # 获取所有评估摘要
    summaries = get_cycle_summaries(cycle_id)
    
    # 获取完整的对话记录 (为防止数据量过大，这里可以只获取最近一轮或摘要)
    all_consultations = db.execute(
        'SELECT session_number, role_name, user_question, llm_reply, timestamp FROM consultations WHERE treatment_cycle_id = ? ORDER BY session_number DESC, id DESC LIMIT 50',
        (cycle_id,)
    ).fetchall()
    
    # 注意：需要一个 admin_cycle_detail.html 模板
    return render_template('admin_cycle_detail.html',
                           cycle=dict(cycle),
                           summaries=summaries,
                           consultations=[dict(row) for row in all_consultations],
                           role_name=ROLE_CONFIG[cycle['role_key']]['name'])

@app.route('/admin/update_plan/<int:cycle_id>/<int:session_number>', methods=['POST'])
@admin_required
def admin_update_plan(cycle_id, session_number):
    """管理员：手动设定下一轮的治疗计划 (即修改本轮评估生成的 llm_plan)"""
    
    new_plan = request.form.get('new_plan')
    action = request.form.get('action') # 'update_plan' or 'end_cycle'

    db = get_db()
    
    if action == 'update_plan':
        if not new_plan:
            return jsonify({"error": "新的计划内容不能为空。"}), 400
            
        # 查找上一轮（即session_number-1）的评估记录，然后更新其llm_plan
        # 逻辑：更新的是本次（session_number）将使用的计划，该计划存储在上一轮的摘要中。
        summary_to_update = session_number - 1
        
        try:
            db.execute('''
                UPDATE session_summaries SET llm_plan = ?
                WHERE treatment_cycle_id = ? AND session_number = ?
            ''', (new_plan, cycle_id, summary_to_update))
            db.commit()
            return jsonify({"success": True, "message": f"周期 #{cycle_id} 第 {session_number} 轮的新计划已成功由管理员修改（修改的是第 {summary_to_update} 轮的摘要）。"})
        except Exception as e:
            return jsonify({"error": f"更新计划失败: {e}"}), 500
            
    elif action == 'end_cycle':
         # 管理员可以直接终结周期
        db.execute('''
            UPDATE treatment_cycles SET status = ?, initial_diagnosis = ? WHERE id = ?
        ''', ('Transferred_Manual_Intervention', new_plan, cycle_id)) # 使用 new_plan 字段作为转诊/中止理由
        db.commit()
        return jsonify({"success": True, "message": f"治疗周期 #{cycle_id} 已由管理员终结并标记为转诊。"}), 200
        
    return jsonify({"error": "无效的操作。"}), 400

# ==============================================================================
# 启动应用
# ==============================================================================

if __name__ == "__main__":
    # 请确保您有 login.html, start_cycle.html, chat.html 模板文件
    app.run(debug=True, host='0.0.0.0', port=5000)