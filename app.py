import io
import random
import os
import csv
from pathlib import Path
from datetime import date
from flask import Flask, render_template, request, redirect, url_for, send_file, flash, session
from werkzeug.security import generate_password_hash, check_password_hash
from models import db, Student, Evaluation
from werkzeug.utils import secure_filename
from utils import reverse_engineer_components, normalize_header, TOTAL_MAX
from pdf_template import build_review1_pdf
from comprehensive_pdf_template import build_comprehensive_pdf
from upload_helpers import map_excel_columns_to_criteria
from review_config import get_review_config
from dotenv import load_dotenv
import sqlalchemy
from sqlalchemy import text
from openpyxl import load_workbook
from models import db, Student, Evaluation, User,Project


APP_DIR = Path(__file__).parent.resolve()
EXPORTS_DIR = APP_DIR / "exports"

def create_app() -> Flask:
    # Load .env if present
    load_dotenv()

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "dev-secret"
    ADMIN_CODE = "APS2026"
    # 📁 Upload folder configuration
    UPLOAD_FOLDER = APP_DIR / "uploads"
    app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

    UPLOAD_FOLDER.mkdir(exist_ok=True)

    # Optional MySQL auto-creation if envs provided; fallback to SQLite
    db_user = os.getenv("DB_USER")
    db_pass = os.getenv("DB_PASS", "")
    db_host = os.getenv("DB_HOST")
    db_port = os.getenv("DB_PORT", "3306")
    db_name = os.getenv("DB_NAME")

    if db_host and db_user and db_name:
        # Ensure database exists
        engine_no_db = sqlalchemy.create_engine(
            f"mysql+pymysql://{db_user}:{db_pass}@{db_host}:{db_port}/?charset=utf8mb4",
            future=True,
        )
        with engine_no_db.connect() as conn:
            conn.execute(text(f"CREATE DATABASE IF NOT EXISTS `{db_name}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"))
        app.config["SQLALCHEMY_DATABASE_URI"] = (
            f"mysql+pymysql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}?charset=utf8mb4"
        )
    else:
        app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{APP_DIR/'app.db'}"

    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    print("Database URI:", app.config["SQLALCHEMY_DATABASE_URI"])
    db.init_app(app)
    with app.app_context():
        db.create_all()

    # 📧 EMAIL FUNCTION START
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart


    def send_email(to_email, subject, body):
        sender_email = os.getenv("EMAIL_USER")
        sender_password = os.getenv("EMAIL_PASS")

        msg = MIMEMultipart()
        msg["From"] = sender_email
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        try:
            server = smtplib.SMTP("smtp.gmail.com", 587)
            server.starttls()
            server.login(sender_email, sender_password)
            server.sendmail(sender_email, to_email, msg.as_string())
            server.quit()
            print("Email sent successfully")
        except Exception as e:
            print("Email sending failed:", e)

    # 📧 EMAIL FUNCTION END

    from flask import send_from_directory

    @app.route("/uploads/<filename>")
    def download_project(filename):
        return send_from_directory(app.config["UPLOAD_FOLDER"], filename)

    @app.route("/approve-project/<int:id>")
    def approve_project(id):

        if session.get("role") != "teacher":
            flash("Access denied", "error")
            return redirect(url_for("login_page"))

        project = Project.query.get_or_404(id)

        project.status = "Approved"

        db.session.commit()

        # 📧 Send email to student
        send_email(
            project.student.email,
            "Project Approved",
            f"""
    Hello {project.student.name},

    Your project "{project.filename}" has been APPROVED by the guide.

    You can check the status in your dashboard.

    Academic Project System
    """
        )

        flash("Project approved", "success")

        return redirect(url_for("teacher_projects"))

    @app.route("/reject-project/<int:id>")
    def reject_project(id):

        if session.get("role") != "teacher":
            flash("Access denied", "error")
            return redirect(url_for("login_page"))

        project = Project.query.get_or_404(id)

        project.status = "Rejected"
        project.feedback = "Please improve the project"

        db.session.commit()

        send_email(
            project.student.email,
            "Project Rejected",
            f"""
    Hello {project.student.name},

    Your project "{project.filename}" was rejected.

    Reason:
    {project.feedback}

    Please update and upload again.
    """
        )

        flash("Project rejected", "error")

        return redirect(url_for("teacher_projects"))
    @app.route("/my-project")
    def my_project():

        if "user_id" not in session:
            return redirect(url_for("login_page"))

        project = Project.query.filter_by(student_id=session["user_id"]).first()

        return render_template("my_project.html", project=project)
    @app.route("/")
    def index():
        if "user_id" in session:
            # Count students from your existing Student model
            student_count = Student.query.count()

            # Count unique guides from Student table
            guide_count = db.session.query(Student.project_guide) \
                .filter(Student.project_guide != None) \
                .distinct().count()

            # Count total evaluations
            project_count = Evaluation.query.count()

            return render_template(
                "home.html",
                students=student_count,
                guides=guide_count,
                projects=project_count
            )

        return render_template("home.html")

    @app.route("/edit-profile", methods=["GET", "POST"])
    def edit_profile():

        if "user_id" not in session:
            return redirect(url_for("login_page"))

        user = User.query.get(session["user_id"])

        if request.method == "POST":
            user.name = request.form["name"]
            user.usn = request.form.get("usn")
            user.roll_number = request.form.get("roll_number")
            user.college_name = request.form.get("college_name")
            user.state = request.form.get("state")

            new_password = request.form.get("new_password")
            if new_password:
                user.set_password(new_password)

            db.session.commit()
            flash("Profile updated successfully!", "success")
            return redirect(url_for("profile"))

        # ✅ THIS WAS MISSING
        return render_template("edit_profile.html", user=user)

    @app.route("/login", methods=["GET", "POST"])
    def login_page():

        # 🔒 If already logged in, redirect based on role
        if "user_id" in session:

            if session.get("role") == "admin":
                return redirect(url_for("admin_dashboard"))

            elif session.get("role") == "teacher":
                return redirect(url_for("upload_csv"))

            else:
                return redirect(url_for("dashboard"))

        if request.method == "POST":

            email = request.form["email"].lower()
            password = request.form["password"]
            admin_code = request.form.get("admin_code")

            user = User.query.filter_by(email=email).first()

            if user and user.check_password(password):

                # 🔐 Check admin access code BEFORE login
                if user.role == "admin":
                    if admin_code != ADMIN_CODE:
                        flash("Invalid admin access code", "error")
                        return redirect(url_for("login_page"))

                # ✅ Create session after verification
                session["user_id"] = user.id
                session["role"] = user.role
                session["name"] = user.name

                flash("Login successful!", "success")

                # 📧 Send login alert email
                send_email(
                    user.email,
                    "Login Alert - Academic Project System",
                    f"""
    Hello {user.name},

    You have successfully logged into the system.

    If this was not you, please contact administrator immediately.

    Thank you.
    """
                )

                # 🔀 Role based redirect
                if user.role == "admin":
                    return redirect(url_for("admin_dashboard"))

                elif user.role == "teacher":
                    return redirect(url_for("upload_csv"))

                else:
                    return redirect(url_for("dashboard"))

            flash("Invalid credentials.", "error")
            return redirect(url_for("login_page"))

        return render_template("login.html")
    @app.route("/register", methods=["GET", "POST"])

    def register_page():
        if request.method == "POST":
            name = request.form["name"]
            email = request.form["email"]
            password = request.form["password"]
            role = request.form["role"]
            teacher_code = request.form.get("teacher_code")

            # 👇 PASTE HERE
            usn = request.form.get("usn")
            roll_number = request.form.get("roll_number")
            college_name = request.form.get("college_name")
            state = request.form.get("state")

            SECRET_CODE = "GNDEC2026"  # 🔒 Change this if you want

            # If teacher selected, verify secret code
            if role == "teacher":
                if teacher_code != SECRET_CODE:
                    flash("Invalid Teacher Access Code.", "error")
                    return redirect(url_for("register_page"))

            # Check if email already exists
            if User.query.filter_by(email=email).first():
                flash("Email already registered.", "error")
                return redirect(url_for("register_page"))

            user = User(
                name=name,
                email=email,
                role=role,
                usn=usn,
                roll_number=roll_number,
                college_name=college_name,
                state=state
            )
            user.set_password(password)

            db.session.add(user)
            db.session.commit()
            send_email(
                email,
                "Welcome to Academic Project System",
                f"""
            Hello {name},

            Your account has been successfully created.
            Role: {role}

            Welcome to the Academic Project Management System.

            Regards,
            System Admin
            """
            )

            flash("Registration successful. Please login.", "success")
            return redirect(url_for("login_page"))

        return render_template("register.html")

    @app.route("/admin")
    def admin_dashboard():

        # 🔒 Only admin allowed
        if "user_id" not in session or session.get("role") != "admin":
            flash("Access denied.", "error")
            return redirect(url_for("login_page"))

        total_students = User.query.filter_by(role="student").count()
        total_teachers = User.query.filter_by(role="teacher").count()
        total_users = User.query.count()
        total_projects = Student.query.count()

        users = User.query.all()

        return render_template(
            "admin_dashboard.html",
            students=total_students,
            teachers=total_teachers,
            users_count=total_users,
            projects=total_projects,
            users=users
        )

    @app.route("/delete-user/<int:user_id>")
    def delete_user(user_id):

        # 🔒 Only admin allowed
        if "user_id" not in session or session.get("role") != "admin":
            flash("Access denied.", "error")
            return redirect(url_for("login_page"))

        user = User.query.get_or_404(user_id)

        # Prevent admin deleting themselves
        if user.id == session["user_id"]:
            flash("You cannot delete your own account.", "error")
            return redirect(url_for("admin_dashboard"))

        db.session.delete(user)
        db.session.commit()

        flash("User deleted successfully.", "success")

        return redirect(url_for("admin_dashboard"))

    @app.route("/change-role/<int:user_id>")
    def change_role(user_id):

        # 🔒 Only admin allowed
        if "user_id" not in session or session.get("role") != "admin":
            flash("Access denied.", "error")
            return redirect(url_for("login_page"))

        user = User.query.get_or_404(user_id)

        # Prevent admin changing their own role
        if user.id == session["user_id"]:
            flash("You cannot change your own role.", "error")
            return redirect(url_for("admin_dashboard"))

        # Toggle role
        if user.role == "student":
            user.role = "teacher"
        elif user.role == "teacher":
            user.role = "student"

        db.session.commit()

        flash("User role updated successfully.", "success")

        return redirect(url_for("admin_dashboard"))
    @app.route("/dashboard")
    def dashboard():
        if "user_id" not in session:
            return redirect(url_for("login_page"))

        user = User.query.get(session["user_id"])

        return render_template("dashboard.html", user=user)

    @app.route("/upload-project", methods=["GET", "POST"])
    def upload_project():

        if "user_id" not in session:
            flash("Please login first.", "error")
            return redirect(url_for("login_page"))

        if request.method == "POST":

            file = request.files["project_file"]

            if file.filename == "":
                flash("No file selected", "error")
                return redirect(url_for("upload_project"))

            filename = secure_filename(file.filename)

            file.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))
            guide_email = "guide@gmail.com"  # later you can store this in database

            send_email(
                guide_email,
                "Student Project Uploaded",
                f"""
            Hello Guide,

            Student {session['name']} has uploaded a project.

            File: {filename}

            Please review it in the system.

            Academic Project System
            """
            )

            # save in database
            project = Project(
                student_id=session["user_id"],
                filename=filename
            )

            db.session.add(project)
            db.session.commit()

            flash("Project uploaded successfully!", "success")

            return redirect(url_for("dashboard"))

        return render_template("upload_project.html")

    @app.route("/teacher-projects")
    def teacher_projects():

        if "user_id" not in session or session.get("role") != "teacher":
            flash("Access denied", "error")
            return redirect(url_for("login_page"))

        projects = Project.query.all()

        return render_template("teacher_projects.html", projects=projects)
    @app.route("/profile")
    def profile():
        if "user_id" not in session:
            flash("Please login first.", "error")
            return redirect(url_for("login_page"))

        user = User.query.get(session["user_id"])
        return render_template("profile.html", user=user)

    @app.route("/forgot-password", methods=["GET", "POST"])
    def forgot_password():

        if request.method == "POST":
            email = request.form["email"].lower()
            user = User.query.filter_by(email=email).first()

            if user:
                otp = random.randint(100000, 999999)

                session["reset_otp"] = str(otp)
                session["reset_user"] = user.id

                send_email(
                    user.email,
                    "OTP for Password Reset",
                    f"""
    Hello {user.name},

    Your OTP for password reset is:

    {otp}

    This OTP is valid for this session only.

    Academic Project System
    """
                )

                flash("OTP sent to your email.", "success")
                return redirect(url_for("verify_otp"))

            flash("Email not found.", "error")

        return render_template("forgot_password.html")

    @app.route("/verify-otp", methods=["GET", "POST"])
    def verify_otp():

        if request.method == "POST":
            entered_otp = request.form["otp"]

            if entered_otp == session.get("reset_otp"):
                return redirect(url_for("reset_password"))

            flash("Invalid OTP", "error")

        return render_template("verify_otp.html")

    @app.route("/reset-password", methods=["GET", "POST"])
    def reset_password():

        user_id = session.get("reset_user")

        if not user_id:
            return redirect(url_for("login_page"))

        user = User.query.get(user_id)

        if request.method == "POST":
            password = request.form["password"]
            confirm_password = request.form["confirm_password"]

            if password != confirm_password:
                flash("Passwords do not match!", "error")
                return redirect(url_for("reset_password"))

            user.set_password(password)
            db.session.commit()

            session.pop("reset_otp", None)
            session.pop("reset_user", None)

            flash("Password reset successful!", "success")
            return redirect(url_for("login_page"))

        return render_template("reset_password.html", user=user)
    @app.route("/logout")
    def logout():
        session.clear()
        flash("Logged out successfully.", "success")
        return redirect(url_for("login_page"))



    @app.route("/upload", methods=["GET", "POST"])
    def upload_csv():

        # 🔒 PROTECT THIS ROUTE (ONLY TEACHERS CAN ACCESS)
        if "user_id" not in session or session.get("role") != "teacher":
            flash("Access denied. Teachers only.", "error")
            return redirect(url_for("login_page"))

        if request.method == "POST":
            # Get phase and review from form
            try:
                phase = int(request.form.get("phase", 1))
                review_no = int(request.form.get("review", 1))
            except (ValueError, TypeError):
                flash("Invalid phase or review number.", "error")
                return redirect(request.url)

            if phase not in [1, 2] or review_no not in [1, 2]:
                flash("Phase and Review must be 1 or 2.", "error")
                return redirect(request.url)

            file = request.files.get("file")
            if not file or file.filename.strip() == "":
                flash("Please choose an .xlsx file.", "error")
                return redirect(request.url)

            filename = file.filename.lower().strip()
            if not filename.endswith(".xlsx"):
                flash("Only .xlsx files are accepted.", "error")
                return redirect(request.url)

            # ✅ YOUR EXISTING EXCEL PROCESSING CODE CONTINUES BELOW
            # (Do NOT remove anything after this in your original code)

            # --- keep all your remaining upload logic here exactly as it is ---
            # Read Excel (.xlsx) with openpyxl
            raw = file.stream.read()
            try:
                wb = load_workbook(io.BytesIO(raw), data_only=True)
            except Exception:
                flash("Could not read the .xlsx file. Please ensure it is a valid Excel file.", "error")
                return redirect(request.url)
            ws = wb.active

            header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), tuple())
            fieldnames = [str(v) if v is not None else "" for v in header_row]
            headers = [normalize_header(h) for h in fieldnames]

            def iter_rows_dict():
                for vals in ws.iter_rows(min_row=2, values_only=True):
                    row = {}
                    for i, key in enumerate(fieldnames):
                        val = vals[i] if i < len(vals) else None
                        row[key] = val
                    yield row
            rows_iter = iter_rows_dict()

            # Map common header names to our keys
            # Required: student name, seat no. Optional: group no, project title, evaluator marks.
            key_map = {}
            for raw in fieldnames or []:
                h = normalize_header(raw)
                # Default: map normalized key to raw header (for dynamic lookup)
                key_map[h] = raw
                
                if h in ("name", "student_name"):
                    key_map["name"] = raw
                elif h in ("seat_no", "seatno", "usn", "univ_seat_no"):
                    key_map["seat_no"] = raw
                elif h in ("total", "total_marks", "average", "avg"):
                    key_map["total"] = raw
                elif h in ("group", "group_no", "group_number", "project_group"):
                    key_map["group_no"] = raw
                elif h in ("project_title", "title"):
                    key_map["project_title"] = raw
                elif h in ("project_guide",):
                    key_map["project_guide"] = raw
                elif h in ("member1", "member_1", "chairperson"):
                    key_map["member1"] = raw
                elif h in ("member2", "member_2"):
                    key_map["member2"] = raw
                elif h in ("internal_guide", "guide", "project_guide"):
                    key_map["internal_guide"] = raw
                elif h in ("literature", "literature_survey"):
                    key_map["literature_survey"] = raw
                elif h in ("problem", "problem_identification"):
                    key_map["problem_identification"] = raw
                elif h in ("presentation", "project_presentation_skill", "presentation_skill"):
                    key_map["presentation"] = raw
                elif h in ("qa", "qna", "question_answer", "question_and_answer_session", "q_a"):
                    # Map to full name to ensure fuzzy match with criteria "Question and answer session"
                    key_map["question_and_answer_session"] = raw

            missing = [k for k in ("name", "seat_no") if k not in key_map]
            if missing:
                flash(f"Excel file missing required columns: {', '.join(missing)}", "error")
                return redirect(request.url)

            # Delete existing evaluations for this specific phase and review only
            try:
                db.session.execute(text(f"DELETE FROM evaluation WHERE phase = {phase} AND review_no = {review_no}"))
                db.session.commit()
            except Exception:
                db.session.rollback()
                flash(f"Failed to delete existing Phase {phase} Review {review_no} data before import.", "error")
                return redirect(request.url)

            created = 0
            for row in rows_iter:
                name = str(row.get(key_map["name"]) or "").strip()
                seat_no = str(row.get(key_map["seat_no"]) or "").strip()
                if not name or not seat_no:
                    continue

                group_no = str(row.get(key_map.get("group_no", ""), "") or "").strip()
                project_title = str(row.get(key_map.get("project_title", ""), "") or "").strip()
                project_guide = str(row.get(key_map.get("project_guide", ""), "") or "").strip()

                student = Student.query.filter_by(seat_no=seat_no).one_or_none()
                if not student:
                    student = Student(name=name, seat_no=seat_no, group_no=group_no, project_title=project_title, project_guide=project_guide)
                    db.session.add(student)
                else:
                    # update all fields if provided (including name for corrections/updates)
                    if name:
                        student.name = name
                    if group_no:
                        student.group_no = group_no
                    if project_title:
                        student.project_title = project_title
                    if project_guide:
                        student.project_guide = project_guide

                # Use dynamic column mapping based on phase/review
                try:
                    comp, member1_comp, member2_comp, guide_comp = map_excel_columns_to_criteria(
                        row, key_map, phase, review_no
                    )
                    total = sum(comp.values())
                except Exception as e:
                    flash(f"Error processing row for {name}: {str(e)}", "error")
                    continue

                # Upsert: one evaluation per student per phase per review
                existing = Evaluation.query.filter_by(student=student, phase=phase, review_no=review_no).one_or_none()
                if existing:
                    existing.phase = phase
                    existing.total_marks = total
                    existing.criteria1 = comp["criteria1"]
                    existing.criteria2 = comp["criteria2"]
                    existing.criteria3 = comp["criteria3"]
                    existing.criteria4 = comp["criteria4"]
                    existing.member1_criteria1 = member1_comp["criteria1"]
                    existing.member1_criteria2 = member1_comp["criteria2"]
                    existing.member1_criteria3 = member1_comp["criteria3"]
                    existing.member1_criteria4 = member1_comp["criteria4"]
                    existing.member2_criteria1 = member2_comp["criteria1"]
                    existing.member2_criteria2 = member2_comp["criteria2"]
                    existing.member2_criteria3 = member2_comp["criteria3"]
                    existing.member2_criteria4 = member2_comp["criteria4"]
                    existing.guide_criteria1 = guide_comp["criteria1"]
                    existing.guide_criteria2 = guide_comp["criteria2"]
                    existing.guide_criteria3 = guide_comp["criteria3"]
                    existing.guide_criteria4 = guide_comp["criteria4"]
                else:
                    evaluation = Evaluation(
                        phase=phase,
                        review_no=review_no,
                        total_marks=total,
                        criteria1=comp["criteria1"],
                        criteria2=comp["criteria2"],
                        criteria3=comp["criteria3"],
                        criteria4=comp["criteria4"],
                        # Individual evaluator marks
                        member1_criteria1=member1_comp["criteria1"],
                        member1_criteria2=member1_comp["criteria2"],
                        member1_criteria3=member1_comp["criteria3"],
                        member1_criteria4=member1_comp["criteria4"],
                        member2_criteria1=member2_comp["criteria1"],
                        member2_criteria2=member2_comp["criteria2"],
                        member2_criteria3=member2_comp["criteria3"],
                        member2_criteria4=member2_comp["criteria4"],
                        guide_criteria1=guide_comp["criteria1"],
                        guide_criteria2=guide_comp["criteria2"],
                        guide_criteria3=guide_comp["criteria3"],
                        guide_criteria4=guide_comp["criteria4"],
                        student=student,
                    )
                    db.session.add(evaluation)
                    created += 1

            db.session.commit()

            # TODO: Update CSV export for new criteria-based system (temporarily disabled)

            if created > 0:
                flash(f"Imported {created} evaluation record(s) for Phase {phase} Review {review_no}.", "success")
            return redirect(url_for("list_students", phase=phase, review=review_no))

        return render_template("upload.html")

    @app.route("/students")
    def list_students():

        # 🔒 Block access if not logged in
        if "user_id" not in session:
            flash("Please login to view students.", "error")
            return redirect(url_for("login_page"))

        # Get phase and review from query params, default to session then Phase 1 Review 1
        phase = request.args.get("phase", session.get("current_phase", 1), type=int)
        review = request.args.get("review", session.get("current_review", 1), type=int)

        session["current_phase"] = phase
        session["current_review"] = review

        # Get review configuration
        config = get_review_config(phase, review)

        students = Student.query.order_by(Student.group_no, Student.name).all()

        # Filter evaluations by phase and review
        data = []
        for s in students:
            ev = Evaluation.query.filter_by(
                student_id=s.id,
                phase=phase,
                review_no=review
            ).first()

            if ev:
                data.append((s, ev))

        return render_template(
            "students.html",
            items=data,
            phase=phase,
            review=review,
            config=config
        )
    @app.route("/students/groupwise")
    def students_groupwise():
        # Session-persistent phase and review
        phase = request.args.get("phase", session.get("current_phase", 1), type=int)
        review = request.args.get("review", session.get("current_review", 1), type=int)
        session["current_phase"] = phase
        session["current_review"] = review
        
        # Get review configuration
        config = get_review_config(phase, review)
        
        # Get all students with their evaluations, grouped by group_no
        students = Student.query.order_by(Student.group_no, Student.name).all()
        
        # Group students by group_no
        groups = {}
        for student in students:
            group_no = student.group_no or "No Group"
            
            # Get evaluation for specific phase and review
            ev = Evaluation.query.filter_by(student=student, phase=phase, review_no=review).first()
            if ev:
                if group_no not in groups:
                    groups[group_no] = []
                groups[group_no].append((student, ev))
        
        return render_template("students_groupwise.html", groups=groups, phase=phase, review=review, config=config)
    
    @app.route("/students/guidewise")
    def students_guidewise():
        # Session-persistent phase and review
        phase = request.args.get("phase", session.get("current_phase", 1), type=int)
        review = request.args.get("review", session.get("current_review", 1), type=int)
        session["current_phase"] = phase
        session["current_review"] = review
        
        # Get review configuration
        config = get_review_config(phase, review)
        
        # Get all students with their evaluations, grouped by guide
        students = Student.query.order_by(Student.name).all()
        
        # Group students by their actual project guide from database
        guides = {}
        
        for student in students:
            ev = Evaluation.query.filter_by(student=student, phase=phase, review_no=review).first()
            if ev and student.project_guide:
                guide_name = student.project_guide.strip()
                
                if guide_name not in guides:
                    guides[guide_name] = []
                guides[guide_name].append((student, ev))
        
        return render_template("students_guidewise.html", guides=guides, phase=phase, review=review, config=config)

    @app.route("/students/individual")
    def students_individual():

        if "user_id" not in session:
            return redirect(url_for("login_page"))

        phase = request.args.get("phase", session.get("current_phase", 1), type=int)
        review = request.args.get("review", session.get("current_review", 1), type=int)
        session["current_phase"] = phase
        session["current_review"] = review

        config = get_review_config(phase, review)

        # 🔒 If student → show only their own record
        if session.get("role") == "student":
            user = User.query.get(session["user_id"])
            student = Student.query.filter_by(name=user.name).first()

            if not student:
                flash("No record found for this student.", "error")
                return redirect(url_for("index"))

            ev = Evaluation.query.filter_by(student=student, phase=phase, review_no=review).first()

            if not ev:
                flash("No evaluation found.", "error")
                return redirect(url_for("index"))

            data = [{
                'student': student,
                'evaluation': ev,
                'member1_total': (ev.member1_criteria1 or 0) + (ev.member1_criteria2 or 0) +
                                 (ev.member1_criteria3 or 0) + (ev.member1_criteria4 or 0),
                'member2_total': (ev.member2_criteria1 or 0) + (ev.member2_criteria2 or 0) +
                                 (ev.member2_criteria3 or 0) + (ev.member2_criteria4 or 0),
                'guide_total': (ev.guide_criteria1 or 0) + (ev.guide_criteria2 or 0) +
                               (ev.guide_criteria3 or 0) + (ev.guide_criteria4 or 0),
            }]

            return render_template("students_individual.html",
                                   students_data=data,
                                   phase=phase,
                                   review=review,
                                   config=config)

        # 👨‍🏫 If teacher → show all students
        students = Student.query.order_by(Student.name).all()
        data = []

        for s in students:
            ev = Evaluation.query.filter_by(student=s, phase=phase, review_no=review).first()
            if ev:
                data.append({
                    'student': s,
                    'evaluation': ev,
                    'member1_total': (ev.member1_criteria1 or 0) + (ev.member1_criteria2 or 0) +
                                     (ev.member1_criteria3 or 0) + (ev.member1_criteria4 or 0),
                    'member2_total': (ev.member2_criteria1 or 0) + (ev.member2_criteria2 or 0) +
                                     (ev.member2_criteria3 or 0) + (ev.member2_criteria4 or 0),
                    'guide_total': (ev.guide_criteria1 or 0) + (ev.guide_criteria2 or 0) +
                                   (ev.guide_criteria3 or 0) + (ev.guide_criteria4 or 0),
                })

        return render_template("students_individual.html",
                               students_data=data,
                               phase=phase,
                               review=review,
                               config=config)
    @app.route("/students/<int:student_id>")
    def student_detail(student_id: int):
        # Session-persistent phase and review
        phase = request.args.get("phase", session.get("current_phase", 1), type=int)
        review = request.args.get("review", session.get("current_review", 1), type=int)
        session["current_phase"] = phase
        session["current_review"] = review
        
        student = Student.query.get_or_404(student_id)
        # Get evaluation for specific phase and review
        ev = Evaluation.query.filter_by(student=student, phase=phase, review_no=review).first()
        
        if not ev:
            flash(f"No evaluation found for Phase {phase} Review {review}", "error")
            return redirect(url_for("list_students", phase=phase, review=review))
        
        # Get review configuration
        config = get_review_config(phase, review)
        
        return render_template("student_detail.html", student=student, ev=ev, phase=phase, review=review, config=config)

    @app.route("/students/<int:student_id>/download")
    def download_review1(student_id: int):
        # Session-persistent phase and review
        phase = request.args.get("phase", session.get("current_phase", 1), type=int)
        review = request.args.get("review", session.get("current_review", 1), type=int)
        session["current_phase"] = phase
        session["current_review"] = review
        
        student = Student.query.get_or_404(student_id)
        # Get evaluation for specific phase and review
        ev = Evaluation.query.filter_by(student=student, phase=phase, review_no=review).first()
        
        if not ev:
            flash(f"No evaluation found for Phase {phase} Review {review}", "error")
            return redirect(url_for("list_students", phase=phase, review=review))
        
        pdf_buffer = build_review1_pdf(student, ev, phase, review)
        filename = f"Phase{phase}_Review{review}_{student.seat_no}_{student.name.replace(' ', '_')}.pdf"
        return send_file(pdf_buffer, as_attachment=True, download_name=filename, mimetype="application/pdf")

    @app.route("/students/<int:student_id>/csv")
    def download_review1_csv(student_id: int):
        # Get phase/review from query params or session
        phase = request.args.get("phase", session.get("current_phase", 1), type=int)
        review = request.args.get("review", session.get("current_review", 1), type=int)
        
        student = Student.query.get_or_404(student_id)
        ev = Evaluation.query.filter_by(student_id=student.id, phase=phase, review_no=review).first()
        if not ev:
            flash(f"No evaluation found for Phase {phase} Review {review}", "error")
            return redirect(url_for("student_detail", student_id=student.id, phase=phase, review=review))

        # Get dynamic configuration
        config = get_review_config(phase, review)
        labels = [c['name'] for c in config['criteria']]
        max_marks = [c['max_marks'] for c in config['criteria']]

        # Prepare per-student CSV with component rows and averages
        bio = io.StringIO()
        writer = csv.writer(bio)
        writer.writerow(["Seat No", student.seat_no])
        writer.writerow(["Name", student.name])
        writer.writerow(["Group No", student.group_no or "-"])
        writer.writerow(["Project Title", student.project_title or "-"])
        writer.writerow(["Phase", phase])
        writer.writerow(["Review", review])
        writer.writerow([])
        writer.writerow(["Component", "Member 1", "Member 2", "Internal Guide", "Average"]) 

        rows = []
        for i in range(1, 5):
            lbl = f"{labels[i-1]} ({max_marks[i-1]})"
            m1 = getattr(ev, f"member1_criteria{i}", 0) or 0
            m2 = getattr(ev, f"member2_criteria{i}", 0) or 0
            g = getattr(ev, f"guide_criteria{i}", 0) or 0
            rows.append((lbl, m1, m2, g))

        member1_total = 0
        member2_total = 0
        guide_total = 0
        avg_total = 0
        for label, m1, m2, g in rows:
            avg = int(round((int(m1) + int(m2) + int(g)) / 3))
            writer.writerow([label, m1, m2, g, avg])
            member1_total += int(m1)
            member2_total += int(m2)
            guide_total += int(g)
            avg_total += avg

        writer.writerow([])
        writer.writerow(["Total (50)", member1_total, member2_total, guide_total, avg_total])

        bio.seek(0)
        filename = f"Phase{phase}_Review{review}_{student.seat_no}_{student.name.replace(' ', '_')}.csv"
        return send_file(io.BytesIO(bio.getvalue().encode("utf-8")), as_attachment=True, download_name=filename, mimetype="text/csv")

    @app.route("/export.csv")
    def download_export_csv():
        # Get phase/review from session or params
        phase = request.args.get("phase", session.get("current_phase", 1), type=int)
        review = request.args.get("review", session.get("current_review", 1), type=int)
        
        # Get dynamic configuration
        config = get_review_config(phase, review)
        labels = [c['name'] for c in config['criteria']]
        
        bio = io.StringIO()
        writer = csv.writer(bio)
        
        # Headers
        header_row = [
            "group_no", "project_title", "seat_no", "name", "phase", "review_no"
        ]
        # Add evaluator-specific headers
        for evaluator in ["member1", "member2", "guide"]:
            for lbl in labels:
                header_row.append(f"{evaluator}_{lbl.lower().replace(' ', '_')}")
            header_row.append(f"{evaluator}_total")
        
        # Add average headers
        for lbl in labels:
            header_row.append(f"avg_{lbl.lower().replace(' ', '_')}")
        header_row.append("avg_total_marks")
        
        writer.writerow(header_row)

        students = Student.query.order_by(Student.group_no, Student.name).all()
        for s in students:
            ev = Evaluation.query.filter_by(student_id=s.id, phase=phase, review_no=review).first()
            if not ev:
                continue
            
            row = [
                s.group_no or "",
                s.project_title or "",
                s.seat_no,
                s.name,
                phase,
                review
            ]
            
            ev_data = {}
            # Evaluate totals for each member
            totals = {"member1": 0, "member2": 0, "guide": 0}
            avgs = {}
            
            for i in range(1, 5):
                m1 = getattr(ev, f"member1_criteria{i}", 0) or 0
                m2 = getattr(ev, f"member2_criteria{i}", 0) or 0
                g = getattr(ev, f"guide_criteria{i}", 0) or 0
                
                ev_data[f"member1_{i}"] = m1
                ev_data[f"member2_{i}"] = m2
                ev_data[f"guide_{i}"] = g
                
                totals["member1"] += m1
                totals["member2"] += m2
                totals["guide"] += g
                
                avgs[i] = int(round((m1 + m2 + g) / 3))

            # Add member marks to row
            for evaluator in ["member1", "member2", "guide"]:
                for i in range(1, 5):
                    row.append(ev_data[f"{evaluator}_{i}"])
                row.append(totals[evaluator])
            
            # Add averages
            avg_sum = 0
            for i in range(1, 5):
                row.append(avgs[i])
                avg_sum += avgs[i]
            row.append(ev.total_marks)
            
            writer.writerow(row)

        bio.seek(0)
        filename = f"Evaluations_Phase{phase}_Review{review}.csv"
        return send_file(io.BytesIO(bio.getvalue().encode("utf-8")), as_attachment=True, download_name=filename, mimetype="text/csv")
    
    @app.route("/summary.pdf")
    def download_summary_pdf():
        # Collect all evaluations grouped by phase and review
        students = Student.query.order_by(Student.name).all()
        
        # Structure: {(phase, review): {'guides': {...}, 'groups': {...}}}
        all_data = {}
        
        # Define all possible phase-review combinations
        phase_review_combos = [(1, 1), (1, 2), (2, 1), (2, 2)]
        
        for phase, review in phase_review_combos:
            guides = {}
            groups = {}
            
            for student in students:
                ev = next((e for e in student.evaluations if e.phase == phase and e.review_no == review), None)
                
                # Add to guides
                if ev and student.project_guide:
                    guide_name = student.project_guide.strip()
                    if guide_name not in guides:
                        guides[guide_name] = []
                    guides[guide_name].append((student, ev))
                
                # Add to groups
                if ev:
                    group_no = student.group_no or "No Group"
                    if group_no not in groups:
                        groups[group_no] = []
                    groups[group_no].append((student, ev))
            
            # Only include if there's data
            if guides or groups:
                all_data[(phase, review)] = {'guides': guides, 'groups': groups}
        
        if not all_data:
            flash("No evaluation data found to generate summary.", "error")
            return redirect(url_for("list_students"))
        
        pdf_buffer = build_comprehensive_pdf(all_data)
        filename = f"CIE_Comprehensive_Report_All_Reviews_{date.today().strftime('%Y%m%d')}.pdf"
        return send_file(pdf_buffer, as_attachment=True, download_name=filename, mimetype="application/pdf")

    return app

if __name__ == "__main__":
    app = create_app()
    app.run(host="127.0.0.1", port=5000, debug=True)
