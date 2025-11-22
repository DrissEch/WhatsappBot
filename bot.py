# bot.py
from flask import Flask, request
from twilio.twiml.messaging_response import MessagingResponse
import random
import json
import os
from datetime import datetime
from fractions import Fraction
import csv
import threading
import traceback

# ---------- إعداد Flask ----------
app = Flask(__name__)

# ---------- ملفات التخزين ----------
STATE_FILE = "students_state.json"
TMP_STATE_FILE = "students_state.tmp"
STUDENTS_CSV = "students.csv"
LOG_CSV = "questions_log.csv"

# ---------- تحميل / حفظ الحالة مع حماية من التلف ----------
state_lock = threading.Lock()

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except json.JSONDecodeError:
            print("Warning: state file JSON corrupted. Resetting state file.")
            try:
                os.replace(STATE_FILE, STATE_FILE + ".corrupt")
            except Exception:
                pass
            return {}
    return {}

def save_state(state):
    with state_lock:
        try:
            with open(TMP_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
            os.replace(TMP_STATE_FILE, STATE_FILE)
        except Exception as e:
            print("Error saving state:", e)
            traceback.print_exc()

# ---------- إنشاء ملفات CSV إن لم تكن موجودة ----------
def ensure_csv():
    if not os.path.exists(STUDENTS_CSV):
        with open(STUDENTS_CSV, "w", newline='', encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["timestamp", "phone", "name"])
    if not os.path.exists(LOG_CSV):
        with open(LOG_CSV, "w", newline='', encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                "timestamp","phone","name","level","round_question_index",
                "question_text","expression_for_eval","user_answer","correct_answer","is_correct","total_points"
            ])

ensure_csv()
students_state = load_state()

# ---------- إعدادات المستويات ----------
LEVELS = {
    1: {"name": "جمع/طرح - عددان","ops": ["+", "-"],"questions_per_round": 3,"min_correct_to_pass": 2,"numbers_count_range": (2, 2),"allow_parentheses": False},
    2: {"name": "جمع/طرح - عدة أعداد","ops": ["+", "-"],"questions_per_round": 3,"min_correct_to_pass": 2,"numbers_count_range": (3, 4),"allow_parentheses": False},
    3: {"name": "إضافة × و ÷ - سلسلة عمليات","ops": ["+", "-", "*", "/"],"questions_per_round": 3,"min_correct_to_pass": 2,"numbers_count_range": (3, 4),"allow_parentheses": False},
    4: {"name": "أقواس وعمليات مركبة","ops": ["+", "-", "*", "/"],"questions_per_round": 3,"min_correct_to_pass": 2,"numbers_count_range": (3, 5),"allow_parentheses": True}
}
POINTS_PER_CORRECT = 1

# ---------- أدوات مساعدة ----------
def phone_clean(raw_from): return raw_from.replace("whatsapp:", "").strip()
def now_ts(): return datetime.utcnow().isoformat()
def save_student_record(phone, name):
    try:
        with open(STUDENTS_CSV, "a", newline='', encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([now_ts(), phone, name])
    except Exception:
        print("Error writing students CSV")
        traceback.print_exc()

def log_question_entry(phone, name, level, round_idx, question_text, expr_eval, user_answer, correct_answer, is_correct, total_points):
    try:
        with open(LOG_CSV, "a", newline='', encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                now_ts(), phone, name, level, round_idx,
                question_text, expr_eval, str(user_answer), str(correct_answer), str(is_correct), total_points
            ])
    except Exception:
        print("Error writing log CSV")
        traceback.print_exc()

def display_number(n):
    if isinstance(n, Fraction):
        if n.denominator == 1:
            val = n.numerator
        else:
            return f"{n.numerator}/{n.denominator}"
    else:
        val = n
    if isinstance(val, int) and val < 0:
        return f"({val})"
    try:
        if float(val) < 0:
            return f"({val})"
    except Exception:
        pass
    return f"{val}"

def rand_int(minv=-12, maxv=12, avoid_zero=False):
    while True:
        v = random.randint(minv, maxv)
        if avoid_zero and v == 0:
            continue
        return v

def eval_expression_fraction(expr_str):
    try:
        value = eval(expr_str, {"Fraction": Fraction})
        return value
    except Exception as e:
        print("eval_expression_fraction error:", e)
        traceback.print_exc()
        return None

def parse_user_answer_to_fraction(s):
    if not s: return None
    s = s.strip().replace(",", ".")
    try: return Fraction(s)
    except:
        if "/" in s:
            try: a,b = s.split("/"); return Fraction(int(a.strip()), int(b.strip()))
            except: return None
        return None

# ---------- توليد سؤال ----------
def generate_question_for_level(level):
    cfg = LEVELS[level]; ops = cfg["ops"]; count_min,count_max = cfg["numbers_count_range"]
    count = random.randint(count_min,count_max); min_n,max_n=-12,12
    numbers = [rand_int(min_n,max_n) for _ in range(count)]
    operations = [random.choice(ops) for _ in range(count-1)]
    # تعديل القسمة لتكون خارجها صحيح
    for i, op in enumerate(operations):
        if op == "/":
            divisor = rand_int(-12,12,avoid_zero=True)
            quotient = rand_int(-12,12)
            numbers[i] = quotient * divisor
            numbers[i+1] = divisor
    parts=[display_number(numbers[0])]
    for i, op in enumerate(operations): parts.append(f"{op} {display_number(numbers[i+1])}")
    display_text=" ".join(parts)
    def frac_repr(n): return f"Fraction({int(n)},{1})"
    expr_parts=[frac_repr(numbers[0])]
    for i, op in enumerate(operations): expr_parts.append(f" {op} "); expr_parts.append(frac_repr(numbers[i+1]))
    expr_for_eval="".join(expr_parts)
    # أقواس إذا مستوى 4
    if cfg.get("allow_parentheses",False) and len(numbers)>=3 and random.random()<0.6:
        start_idx=random.randint(0,len(numbers)-2); end_idx=random.randint(start_idx+1,len(numbers)-1)
        tokens=[]; [tokens.append(frac_repr(numbers[i])) or (i<len(operations) and tokens.append(f" {operations[i]} ")) for i in range(len(numbers))]
        num_token_pos=[i*2 for i in range(len(numbers))]; start_pos=num_token_pos[start_idx]; end_pos=num_token_pos[end_idx]
        tokens[start_pos]="("+tokens[start_pos]; tokens[end_pos]=tokens[end_pos]+")"; expr_for_eval="".join(tokens)
    result_fraction = eval_expression_fraction(expr_for_eval)
    if result_fraction is None: return generate_question_for_level(level)
    explanation = build_solution_explanation(numbers, operations, expr_for_eval, result_fraction)
    return {"display": display_text, "expr_eval": expr_for_eval, "answer": result_fraction, "explanation": explanation}

def build_solution_explanation(numbers, operations, expr_for_eval, result_fraction):
    lines=[]; display=[display_number(numbers[0])]
    for i, op in enumerate(operations): display.append(f"{op} {display_number(numbers[i+1])}")
    lines.append("السؤال: "+ " ".join(display))
    if any(op in ["*","/"] for op in operations): lines.append("نذكّر بترتيب العمليات: نقوم أولًا بالضرب والقسمة من اليسار لليسار، ثم الجمع والطرح.")
    else: lines.append("العمليات هنا جمع وطرح فقط، ننفّذ من اليسار إلى اليمين.")
    try:
        cur_ops = operations[:]; cur_nums = numbers[:]; detailed=[]; i=0
        while i<len(cur_ops):
            if cur_ops[i] in ["*","/"]:
                a=Fraction(cur_nums[i]); b=Fraction(cur_nums[i+1]); sign="×" if cur_ops[i]=="*" else "÷"
                res=a*b if cur_ops[i]=="*" else a/b
                detailed.append(f"حساب {display_number(cur_nums[i])} {sign} {display_number(cur_nums[i+1])} = {res}")
                cur_nums[i]=res; del cur_nums[i+1]; del cur_ops[i]
            else: i+=1
        res=Fraction(cur_nums[0])
        for idx_op, op in enumerate(cur_ops):
            nxt=Fraction(cur_nums[idx_op+1]); prev=res
            res=res+nxt if op=="+" else res-nxt
            detailed.append(f"{prev} {op} {nxt} = {res}")
        lines.extend(detailed)
    except: lines.append("تم حساب التعبير رياضيًا للحصول على النتيجة النهائية.")
    lines.append(f"النتيجة الصحيحة: {result_fraction}")
    return "\n".join(lines)

# ---------- حالة المستخدم ----------
def init_user_state(phone, name=None):
    now=datetime.utcnow().isoformat()
    state={"name":name if name else "","level":1,"round_question_index":0,"round_correct":0,"round_total_asked":0,
           "awaiting_name":True if not name else False,"waiting_continue":False,"current_question":None,"total_points":0,"last_active":now}
    students_state[phone]=state; save_state(students_state); return state
def get_user(phone): return students_state[phone] if phone in students_state else init_user_state(phone)
def save_user(phone,state): state["last_active"]=datetime.utcnow().isoformat(); students_state[phone]=state; save_state(students_state)

def ask_new_question_for_user(phone):
    user=get_user(phone); level=user["level"]; q=generate_question_for_level(level)
    user["round_question_index"]+=1; user["round_total_asked"]+=1
    user["current_question"]={"display":q["display"],"expr_eval":q["expr_eval"],"answer":str(q["answer"]),"explanation":q["explanation"]}
    save_user(phone,user)
    qno=user["round_question_index"]; total_qs=LEVELS[level]["questions_per_round"]
    header=f"📘 المستوى {level} — السؤال {qno}/{total_qs}\n🔢 نقاطك: {user['total_points']}\n\n"
    body=f"{q['display']}\n\n✍️ اكتب الجواب (مثال: 3 أو 1/2 أو 0.5)."
    return header+body

def process_user_answer(phone, incoming_text):
    user=get_user(phone); resp_msgs=[]
    if user.get("waiting_continue", False):
        txt=incoming_text.strip().lower()
        if txt in ["نعم","yes","y","oui"]: user["waiting_continue"]=False; save_user(phone,user); next_q=ask_new_question_for_user(phone); return "حسناً، نتابع!\n\n"+next_q
        elif txt in ["لا","no","n","non"]: user["waiting_continue"]=False; save_user(phone,user); return "حسناً! يمكنك العودة في أي وقت وكتابة: ابدأ"
        else: return "أجب بـ 'نعم' أو 'لا' فقط للمتابعة."
    if not user.get("current_question"): return "لا يوجد سؤال حالي. أرسل 'ابدأ' لبدء جولة جديدة."
    cq=user["current_question"]
    try: correct_fraction=Fraction(cq.get("answer"))
    except:
        correct_fraction = eval_expression_fraction(cq.get("expr_eval")) if cq.get("expr_eval") else None
    parsed=parse_user_answer_to_fraction(incoming_text)
    if parsed is None: return "لم أتمكّن من فهم إجابتك. اكتب عددًا صحيحًا أو كسريًا مثل 3 أو 1/2 أو 0.5."
    try: is_correct=float(parsed)==float(correct_fraction)
    except: is_correct=False
    name=user.get("name","")
    log_question_entry(phone,name,user["level"],user["round_question_index"],cq.get("display"),cq.get("expr_eval"),str(parsed),str(correct_fraction),is_correct,user["total_points"])
    if is_correct: user["round_correct"]+=1; user["total_points"]+=POINTS_PER_CORRECT; resp_msgs.append(f"✅ صحيح! نقطة مكتسبة. نقاطك الآن: {user['total_points']}")
    else: resp_msgs.append("❌ خطأ."); resp_msgs.append("الشرح:"); resp_msgs.append(cq.get("explanation","الشرح غير متوفر."))
    user["current_question"]=None
    level_cfg=LEVELS[user["level"]]
    if user["round_total_asked"]>=level_cfg["questions_per_round"]:
        corrects=user["round_correct"]
        if corrects>=level_cfg["min_correct_to_pass"]:
            if user["level"]<max(LEVELS.keys()): user["level"]+=1; resp_msgs.append(f"\n⬆️ نجاح في هذه الجولة! انتقلت إلى المستوى {user['level']}.")
            else: resp_msgs.append("\n🏆 أحسنت! أنهيت أعلى مستوى.")
            user["round_correct"]=0; user["round_total_asked"]=0; user["round_question_index"]=0; user["waiting_continue"]=True; save_user(phone,user)
            resp_msgs.append("\nهل تريد الاستمرار إلى الجولة التالية؟ (أجب: نعم / لا)"); return "\n".join(resp_msgs)
        elif corrects==1:
            resp_msgs.append("\n🔁 حصلت على إجابة صحيحة واحدة؛ ستبقى في نفس المستوى لمحاولة أخرى.")
            user["round_correct"]=0; user["round_total_asked"]=0; user["round_question_index"]=0; user["waiting_continue"]=True; save_user(phone,user)
            resp_msgs.append("\nهل تريد إعادة المحاولة في نفس المستوى؟ (أجب: نعم / لا)"); return "\n".join(resp_msgs)
        else:
            user["round_correct"]=0; user["round_total_asked"]=0; user["round_question_index"]=0; user["level"]=max(1,user["level"]-1); user["waiting_continue"]=True; save_user(phone,user)
            resp_msgs.append(f"\n⬇️ لم تحرز أي إجابة صحيحة، نزلت إلى المستوى {user['level']}."); resp_msgs.append("\nهل تريد الاستمرار؟ (أجب: نعم / لا)"); return "\n".join(resp_msgs)
    save_user(phone,user); next_q=ask_new_question_for_user(phone); resp_msgs.append("\n🔹 سؤال جديد:\n"+next_q)
    return "\n".join(resp_msgs)

# ---------- webhook ----------
@app.route("/webhook", methods=["POST"])
def webhook():
    try:
        incoming=request.values.get('Body','').strip()
        raw_from=request.values.get('From','')
        phone=phone_clean(raw_from); user=get_user(phone)
        resp=MessagingResponse(); text=incoming
        if text.lower() in ["إعادة","reset","restart"]:
            students_state.pop(phone,None); save_state(students_state); init_user_state(phone)
            resp.message("تم إعادة ضبط حالتك. أرسل 'ابدأ' للبدء من جديد."); return str(resp)
        if text.lower() in ["إحصائياتي","stats","mystats"]:
            msg=(f"📊 {user.get('name','')} - إحصائياتك:\nمستوى: {user['level']}\nنقاط: {user['total_points']}\nسؤال الجولة الحالي: {user.get('round_question_index',0)}\nإجابات صحيحة في الجولة: {user.get('round_correct',0)}")
            resp.message(msg); return str(resp)
        if text.lower() in ["ابدأ","start"]:
            if not user.get("name"): user["awaiting_name"]=True; save_user(phone,user); resp.message("مرحبًا! ما هو اسمك الكامل؟"); return str(resp)
            else:
                user["awaiting_name"]=False
                if user.get("waiting_continue",False): resp.message("هل تريد المتابعة؟ أجب: نعم أو لا."); return str(resp)
                qtext=ask_new_question_for_user(phone); resp.message(f"مرحبًا مجددًا {user.get('name','')}!\n\n"+qtext); return str(resp)
        if user.get("awaiting_name",False):
            name=text.strip(); user["name"]=name; user["awaiting_name"]=False; user["waiting_continue"]=False
            save_user(phone,user); save_student_record(phone,name); qtext=ask_new_question_for_user(phone)
            resp.message(f"أهلًا {name} 👋\nسنبدأ الآن.\n\n"+qtext); return str(resp)
        if user.get("waiting_continue",False):
            txt=text.strip().lower()
            if txt in ["نعم","yes","y","oui"]: user["waiting_continue"]=False; save_user(phone,user); qtext=ask_new_question_for_user(phone); resp.message("حسناً، نتابع!\n\n"+qtext); return str(resp)
            elif txt in ["لا","no","n","non"]: user["waiting_continue"]=False; save_user(phone,user); resp.message("حسناً! يمكنك العودة في أي وقت وكتابة: ابدأ"); return str(resp)
            else: resp.message("أجب بـ 'نعم' أو 'لا' فقط."); return str(resp)
        if not user.get("current_question"): resp.message("لا يوجد سؤال حالي. أرسل 'ابدأ' لبدء جولة جديدة أو 'إحصائياتي' لعرض التقدّم."); return str(resp)
        result_text=process_user_answer(phone,text); resp.message(result_text); return str(resp)
    except Exception as e:
        print("Unhandled exception in webhook:", e); traceback.print_exc()
        resp=Messaging
if __name__ == "__main__":
    print("Starting bot on port 5000")
    app.run(host="0.0.0.0", port=5000, debug=True)