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
from models import db, Student, Evaluation, User, Project, SubmissionDeadline
from datetime import datetime
from werkzeug.utils import secure_filename
import os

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
            conn.execute(text(
                f"CREATE DATABASE IF NOT EXISTS `{db_name}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"))
        app.config["SQLALCHEMY_DATABASE_URI"] = (
            f"mysql+pymysql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}?charset=utf8mb4"
        )
    else:
        app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{APP_DIR / 'app.db'}"

    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    print("Database URI:", app.config["SQLALCHEMY_DATABASE_URI"])
    db.init_app(app)
    with app.app_context():
        db.create_all()

    # 📧 EMAIL FUNCTION START
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    import json

    @app.template_filter('from_json')
    def from_json_filter(value):
        try:
            return json.loads(value) if value else []
        except:
            return []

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

    @app.route("/approve-project/<int:id>", methods=["POST"])
    def approve_project(id):
        if session.get("role") != "teacher":
            flash("Access denied", "error")
            return redirect(url_for("login_page"))

        project = Project.query.get_or_404(id)

        # Get marks from the form
        marks_given = request.form.get("marks")

        project.status = "Approved"
        project.marks = marks_given  # Save the marks
        project.feedback = "Project approved with marks."

        db.session.commit()

        # 📧 Send email with Marks included
        try:
            send_email(
                project.student.email,
                "Project Approved & Marks Assigned",
                f"Hello {project.student.name},\n\nYour project '{project.project_name}' has been APPROVED.\n\nMarks Awarded: {marks_given}/100\n\nGroup ID: {project.group_no}"
            )
        except Exception as e:
            print(f"Email error: {e}")

        flash(f"Group {project.group_no} Approved with {marks_given} marks!", "success")
        return redirect(url_for("teacher_dashboard"))

    @app.route("/reject-project/<int:id>", methods=["POST"])
    def reject_project(id):
        if session.get("role") != "teacher":
            flash("Access denied", "error")
            return redirect(url_for("login_page"))

        project = Project.query.get_or_404(id)
        feedback = request.form.get("feedback")

        if not feedback:
            flash("Rejection feedback is required.", "warning")
            return redirect(url_for("teacher_projects"))

        project.status = "Rejected"
        project.feedback = feedback
        db.session.commit()

        # 📧 Send email to the Team Leader
        try:
            send_email(
                project.student.email,
                "Project Action Required: Rejected",
                f"Hello {project.student.name},\n\nYour project file '{project.filename}' has been rejected.\n\nReason: {feedback}\n\nPlease revise your work and upload the updated file."
            )
        except Exception as e:
            print(f"Email error: {e}")

        flash("Project rejected and feedback sent.", "error")
        return redirect(url_for("teacher_dashboard"))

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

            user.name = request.form.get("name")
            user.email = request.form.get("email")

            if user.role == "student":
                user.usn = request.form.get("usn")
                user.roll_number = request.form.get("roll_number")
                user.college_name = request.form.get("college_name")
                user.state = request.form.get("state")

            if user.role == "teacher":
                user.phone = request.form.get("phone")
                user.college_teacher = request.form.get("college_teacher")

            db.session.commit()

            flash("Profile updated successfully", "success")

            return redirect(url_for("profile"))

        return render_template("edit_profile.html", user=user)

    @app.route("/change-password", methods=["GET", "POST"])
    def change_password():

        if "user_id" not in session:
            return redirect(url_for("login_page"))

        user = User.query.get(session["user_id"])

        if request.method == "POST":

            current_password = request.form["current_password"]
            new_password = request.form["new_password"]
            confirm_password = request.form["confirm_password"]

            if not user.check_password(current_password):
                flash("Current password is incorrect", "error")
                return redirect(url_for("change_password"))

            if new_password != confirm_password:
                flash("Passwords do not match", "error")
                return redirect(url_for("change_password"))

            user.set_password(new_password)
            db.session.commit()

            flash("Password changed successfully", "success")
            return redirect(url_for("profile"))

        return render_template("change_password.html")

    @app.route("/login", methods=["GET", "POST"])
    def login_page():

        if "user_id" in session:

            if session.get("role") == "admin":
                return redirect(url_for("admin_dashboard"))

            elif session.get("role") == "teacher":
                return redirect(url_for("teacher_dashboard"))

            else:
                return redirect(url_for("dashboard"))

        if request.method == "POST":

            email = request.form["email"].lower()
            password = request.form["password"]

            user = User.query.filter_by(email=email).first()

            if user and user.check_password(password):

                session["user_id"] = user.id
                session["role"] = user.role
                session["name"] = user.name

                flash("Login successful!", "success")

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

                # Role based redirect
                if user.role == "admin":
                    return redirect(url_for("admin_dashboard"))

                elif user.role == "teacher":
                    return redirect(url_for("teacher_dashboard"))

                elif user.role == "coordinator":  # 👈 ADD THIS
                    return redirect(url_for("coordinator_dashboard"))

                else:
                    return redirect(url_for("dashboard"))

            flash("Invalid credentials.", "error")

        return render_template("login.html")

    @app.route("/teacher-dashboard")
    def teacher_dashboard():
        # 1. Make sure someone is actually logged in
        if "user_id" not in session:
            return redirect(url_for("login_page"))

        # 2. Get the user from the database
        user = User.query.get(session["user_id"])

        # 3. Safety Check: Kick them out if they aren't a teacher
        if not user or user.role != "teacher":
            flash("Unauthorized access.", "error")
            return redirect(url_for("dashboard"))

        # 4. Grab ONLY projects assigned to this logged-in teacher
        my_assigned_projects = Project.query.filter_by(guide_email=user.email).all()

        # 5. Unpack the JSON team data so the HTML can read it
        import json
        for project in my_assigned_projects:
            if project.partners_data:
                project.team_members = json.loads(project.partners_data)
            else:
                project.team_members = []

        # 6. Send the projects to your brand new HTML file
        return render_template("teacher_dashboard.html", user=user, projects=my_assigned_projects)

    @app.route("/coordinator_dashboard")
    def coordinator_dashboard():

        if session.get("role") != "coordinator":
            flash("Access denied", "error")
            return redirect(url_for("login_page"))

        return render_template("coordinator_dashboard.html")

    @app.route("/register", methods=["GET", "POST"])
    def register_page():

        if request.method == "POST":
            print("POST HIT")

            print("FORM DATA:", request.form)

            name = request.form.get("name")
            email = request.form.get("email")
            password = request.form.get("password")
            role = request.form.get("role")  # ✅ FIXED

            if not role:
                flash("Please select a role", "error")
                return redirect(url_for("register_page"))

            teacher_code = request.form.get("teacher_code")
            coordinator_code = request.form.get("coordinator_code")
            admin_code = request.form.get("admin_code")

            usn = request.form.get("usn")
            roll_number = request.form.get("roll_number")
            college_name = request.form.get("college_name")
            state = request.form.get("state")

            SECRET_CODE = "GNDEC2026"
            COORDINATOR_CODE = "COORD2026"

            # ✅ Teacher validation
            if role == "teacher":
                if teacher_code != SECRET_CODE:
                    flash("Invalid Teacher Access Code.", "error")
                    return redirect(url_for("register_page"))

            # ✅ Coordinator validation
            if role == "coordinator":
                if coordinator_code != COORDINATOR_CODE:
                    flash("Invalid Coordinator Access Code.", "error")
                    return redirect(url_for("register_page"))

            # ✅ Admin validation
            if role == "admin":
                if admin_code != ADMIN_CODE:
                    flash("Invalid Admin Access Code", "error")
                    return redirect(url_for("register_page"))

            # ✅ Email exists check
            if User.query.filter_by(email=email).first():
                flash("Email already registered.", "error")
                return redirect(url_for("register_page"))

            # ✅ Create user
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

            # ✅ Email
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
        if "user_id" not in session or session.get("role") != "admin":
            flash("Access denied.", "error")
            return redirect(url_for("login_page"))

        # Fetch counts for the cards
        total_students = User.query.filter_by(role="student").count()
        total_teachers = User.query.filter_by(role="teacher").count()
        total_users = User.query.count()

        total_projects = Project.query.count()
        approved_projects = Project.query.filter_by(status="Approved").count()
        rejected_projects = Project.query.filter_by(status="Rejected").count()
        pending_projects = Project.query.filter_by(status="Pending").count()

        # Get the User object for the Admin (fixes the UndefinedError)
        user = User.query.get(session["user_id"])

        # Get all users and projects to pass to the JavaScript filter
        users = User.query.all()

        # We query projects and join with students to get Group Numbers and Project Titles
        projects_list = Project.query.all()

        return render_template(
            "admin_dashboard.html",
            user=user,
            students=total_students,
            teachers=total_teachers,
            users_count=total_users,
            projects=total_projects,
            approved=approved_projects,
            rejected=rejected_projects,
            pending=pending_projects,
            users=users,
            projects_list=projects_list  # <--- PASS THIS TO THE TEMPLATE
        )

    from datetime import datetime

    @app.route("/set-deadline", methods=["GET", "POST"])
    def set_deadline():

        if session.get("role") != "admin":
            flash("Access denied", "error")
            return redirect(url_for("login_page"))

        if request.method == "POST":
            date_value = request.form["deadline"]

            deadline = SubmissionDeadline(deadline=datetime.strptime(date_value, "%Y-%m-%d"))

            db.session.add(deadline)
            db.session.commit()

            flash("Submission deadline set successfully", "success")

            return redirect(url_for("admin_dashboard"))

        return render_template("set_deadline.html")


    @app.route("/upload-project", methods=["GET", "POST"])
    def upload_project():
        # 1. Security Check
        if "user_id" not in session:
            flash("Please login first.", "error")
            return redirect(url_for("login_page"))

        user = User.query.get(session["user_id"])

        if request.method == "POST":
            # 2. File Validation
            file = request.files.get("project_file")
            if not file or file.filename == "":
                flash("No file selected", "error")
                return redirect(url_for("upload_project"))

            # 3. Secure and Save the File
            filename = secure_filename(file.filename)
            file.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))

            # 4. Database Logic: Update or Create (The "Upsert" Logic)
            # We look for an existing project record linked to this team leader
            project = Project.query.filter_by(student_id=user.id).first()

            if project:
                # Update existing project record with the new file
                project.filename = filename
                project.project_name = request.form.get("project_name", project.project_name)
                project.status = "Pending"  # Reset status so teacher knows it's a new version
                project.upload_date = datetime.utcnow()
                flash("Project file updated successfully!", "success")
            else:
                # Create a new record if one doesn't exist (Gatekeeper Fallback)
                project = Project(
                    student_id=user.id,
                    filename=filename,
                    project_name=request.form.get("project_name", "New Project"),
                    status="Pending",
                    upload_date=datetime.utcnow()
                )
                db.session.add(project)
                flash("Project uploaded successfully!", "success")

            # 5. Save changes to DB
            db.session.commit()
            return redirect(url_for("dashboard"))

        return render_template("upload_project.html")



    import json
    from datetime import date

    @app.route("/setup-team", methods=["GET", "POST"])
    def setup_team():
        if "user_id" not in session or session.get("role") != "student":
            return redirect(url_for("login_page"))

        user = User.query.get(session["user_id"])
        existing_project = Project.query.filter_by(student_id=user.id).first()

        if existing_project:
            return redirect(url_for("dashboard"))

        if request.method == "POST":
            # 1. Collect Partners
            partners = []
            for i in range(1, 4):
                p_name = request.form.get(f"p{i}_name")
                p_usn = request.form.get(f"p{i}_usn")
                p_email = request.form.get(f"p{i}_email")

                if p_name and p_name.strip() != "":
                    partners.append({
                        "name": p_name.strip(),
                        "usn": p_usn.strip() if p_usn else "",
                        "email": p_email.strip() if p_email else ""
                    })

            # 2. Add Leader
            partners.append({"name": user.name, "usn": user.usn, "email": user.email})

            # 3. Generate Group ID
            count = Project.query.count() + 1
            new_group_no = f"GNDEC-{date.today().year}-{count:03d}"

            # 4. Save to Database
            new_project = Project(
                group_no=new_group_no,
                student_id=user.id,
                partners_data=json.dumps(partners),
                status="Pending",
                project_name="Pending Selection"
            )
            db.session.add(new_project)
            db.session.commit()

            flash("Team Registered! Now, please select your project domain.", "success")
            return redirect(url_for("dashboard"))

        return render_template("setup_team.html", user=user)
    @app.route("/profile")
    def profile():

        if "user_id" not in session:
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

    @app.route("/admin/team-leaders")
    def view_team_leaders():
        # Fetch all projects because they contain the Group IDs and Partner data
        projects = Project.query.all()
        return render_template("team_leaders_list.html", projects=projects)

    @app.route("/admin/view-teams")
    def view_teams():
        # Security: Ensure only Admin or Coordinator can see this
        if session.get("role") not in ["admin", "coordinator"]:
            flash("Access Denied", "error")
            return redirect(url_for("login_page"))

        # Fetch all projects to show the Group IDs and Partners
        projects = Project.query.all()

        return render_template("team_leaders_list.html", projects=projects)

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

    # 1. Define the official list of domains from the college document globally
    PROJECT_DOMAINS = [
        "Block Chain",
        "Artificial intelligence",
        "Machine Learning",
        "Robotics",
        "Web Design",
        "Networking",
        "Data Analytics/Data Sciences",
        "Cloud Computing",
        "Mobile App Development",
        "Data Bases/Geo Spatial Data Bases",
        "Cyber Security",
        "IoT",
        "Deep Learning",
        "Virtual Reality",
        "Game Development",
        "System Software",
        "Other Applications relevant to Society/Recent technological trends"
    ]

    @app.route("/dashboard")
    def dashboard():
        if "user_id" not in session:
            return redirect(url_for("login_page"))

        user = User.query.get(session["user_id"])

        # --- ADD THIS SAFETY CHECK HERE ---
        if not user:
            session.clear()  # Clears the corrupted memory
            flash("Session expired. Please log in again.", "error")
            return redirect(url_for("login_page"))
        # ----------------------------------

        if user.role == "student":
            project = Project.query.filter_by(student_id=user.id).first()

            # Calculate how many teams have taken each domain
            domain_counts = {domain: 0 for domain in PROJECT_DOMAINS}

            # Count all existing projects that aren't "Pending Selection"
            active_projects = Project.query.filter(Project.project_name != "Pending Selection").all()
            for p in active_projects:
                if p.project_name in domain_counts:
                    domain_counts[p.project_name] += 1

            # We pass the domain_counts dictionary to the HTML so it knows what to disable
            return render_template("student_dashboard.html", user=user, project=project, domain_counts=domain_counts)

        return redirect(url_for("index"))

    @app.route("/select-domain", methods=["POST"])
    def select_domain():
        if "user_id" not in session:
            return redirect(url_for("login_page"))

        domain_choice = request.form.get("domain")
        project = Project.query.filter_by(student_id=session["user_id"]).first()
        user = User.query.get(session["user_id"])

        if project:
            # 1. Check if the domain is already full (Max 3 teams per domain)
            current_count = Project.query.filter_by(project_name=domain_choice).count()
            if current_count >= 3:
                flash(f"Sorry, '{domain_choice}' is already full. Please select another.", "error")
                return redirect(url_for("dashboard"))

            # Save the Domain choice
            project.project_name = domain_choice

            # 🤖 --- AUTOMATIC GUIDE ALLOCATION LOGIC ---
            # Update these names and emails to match your real teachers
            DOMAIN_GUIDES = {
                "Machine Learning": [
                    {"name": "Prof. Sharma", "email": "sakshikulkarni12195@gmail.com"},
                    {"name": "Dr. Kumar", "email": "kulksakshi123@gmail.com"}
                ],
                "Web Design": [
                    {"name": "Prof. Gupta", "email": "gupta@gndec.edu"}
                ],
                "Block Chain": [
                    {"name": "Dr. Reddy", "email": "reddy@gndec.edu"}
                ],
                "Cloud Computing": [
                    {"name": "Prof. Verma", "email": "verma@gndec.edu"}
                ]
            }

            # Find available teachers for the chosen domain
            available_guides = DOMAIN_GUIDES.get(domain_choice, [])

            if available_guides:
                # LOAD BALANCING: Pick the teacher with the fewest projects
                selected_guide = available_guides[0]
                min_load = 999

                for guide in available_guides:
                    current_load = Project.query.filter_by(guide_name=guide["name"]).count()
                    if current_load < min_load:
                        min_load = current_load
                        selected_guide = guide

                # Save the allocated guide to your new database columns
                project.guide_name = selected_guide["name"]
                project.guide_email = selected_guide["email"]
            else:
                # Fallback if domain is not in dictionary
                project.guide_name = "Department Coordinator"
                project.guide_email = "admin@gndec.edu"

            db.session.commit()
            # --------------------------------------------

            # 📧 --- SEND EMAILS TO STUDENTS AND THE GUIDE ---
            if project.partners_data:
                partners = json.loads(project.partners_data)
                team_roster = "\n".join([f"- {p['name']} ({p.get('usn', 'N/A')})" for p in partners])

                # Notify Students
                for partner in partners:
                    if partner.get("email"):
                        try:
                            send_email(
                                partner["email"],
                                "Project Confirmation & Guide Assigned",
                                f"Hello {partner['name']},\n\n"
                                f"Your domain '{domain_choice}' is confirmed.\n\n"
                                f"📌 YOUR ASSIGNED GUIDE: {project.guide_name}\n"
                                f"📧 CONTACT: {project.guide_email}\n\n"
                                f"Group ID: {project.group_no}\n"
                                f"Team Members:\n{team_roster}"
                            )
                        except Exception as e:
                            print(f"Student email failed: {e}")

                # Notify the Teacher
                if project.guide_email and project.guide_email != "admin@gndec.edu":
                    try:
                        send_email(
                            project.guide_email,
                            f"New Project Team Assigned: {project.group_no}",
                            f"Hello {project.guide_name},\n\n"
                            f"A new student team has been automatically assigned to you for the '{domain_choice}' domain.\n\n"
                            f"Group ID: {project.group_no}\n"
                            f"Team Members:\n{team_roster}\n\n"
                            f"Please log in to your portal to view their synopsis and grade them."
                        )
                    except Exception as e:
                        print(f"Guide email failed: {e}")

            flash(f"Domain confirmed! {project.guide_name} has been assigned as your guide.", "success")

        return redirect(url_for("dashboard"))
        return redirect(url_for("dashboard"))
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
                    student = Student(name=name, seat_no=seat_no, group_no=group_no, project_title=project_title,
                                      project_guide=project_guide)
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
            lbl = f"{labels[i - 1]} ({max_marks[i - 1]})"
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
        return send_file(io.BytesIO(bio.getvalue().encode("utf-8")), as_attachment=True, download_name=filename,
                         mimetype="text/csv")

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
        return send_file(io.BytesIO(bio.getvalue().encode("utf-8")), as_attachment=True, download_name=filename,
                         mimetype="text/csv")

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
