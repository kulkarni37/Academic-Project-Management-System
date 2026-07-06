from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

db = SQLAlchemy()


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    email = db.Column(db.String(120), unique=True)
    password_hash = db.Column(db.String(200))
    role = db.Column(db.String(20))  # admin, teacher, coordinator, student

    # Student specific
    usn = db.Column(db.String(50))
    roll_number = db.Column(db.String(50))
    college_name = db.Column(db.String(150))
    state = db.Column(db.String(100))

    # Teacher specific
    specialization = db.Column(db.String(100))  # e.g. AI, Web, IoT

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Project(db.Model):

    marks = db.Column(db.Integer, nullable=True)  # Field to store marks
    id = db.Column(db.Integer, primary_key=True)

    # Auto-generated Group Number (e.g., GNDEC-2026-001)
    group_no = db.Column(db.String(50), unique=True)

    # Leader Link
    student_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    # Project Info
    project_name = db.Column(db.String(255), default="Untitled Project")
    domain = db.Column(db.String(100))

    # Team Data (Stores JSON string of the 4 members: Name, Email, USN)
    partners_data = db.Column(db.Text)

    # File Management
    filename = db.Column(db.String(200))
    upload_date = db.Column(db.DateTime, default=datetime.utcnow)

    # Workflow Status
    status = db.Column(db.String(20), default="Pending")  # Pending, Approved, Rejected
    feedback = db.Column(db.String(500))
    # Add these two lines for the automatic guide allocation
    guide_name = db.Column(db.String(100), nullable=True, default="Pending Assignment")
    guide_email = db.Column(db.String(100), nullable=True)

    # Allocation Link (Which teacher is guiding this group)
    teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    # Relationships
    student = db.relationship("User", foreign_keys=[student_id], backref="led_projects")
    guide = db.relationship("User", foreign_keys=[teacher_id], backref="guided_projects")


class WeeklyDiary(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey('project.id'))
    week_number = db.Column(db.Integer)
    content = db.Column(db.Text)
    submission_date = db.Column(db.DateTime, default=datetime.utcnow)


# --- Keep your existing Student & Evaluation models for the CSV marks system ---

class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    group_no = db.Column(db.String(50))
    project_title = db.Column(db.String(255))
    project_guide = db.Column(db.String(128))
    seat_no = db.Column(db.String(64), nullable=False, index=True)
    name = db.Column(db.String(128), nullable=False)
    evaluations = db.relationship("Evaluation", backref="student", lazy=True, cascade="all, delete-orphan")


class Evaluation(db.Model):
    __table_args__ = (db.UniqueConstraint('student_id', 'phase', 'review_no', name='uq_eval_student_phase_review'),)
    id = db.Column(db.Integer, primary_key=True)
    phase = db.Column(db.Integer, default=1, nullable=False)
    review_no = db.Column(db.Integer, default=1, nullable=False)
    total_marks = db.Column(db.Integer, nullable=False)
    criteria1 = db.Column(db.Integer, nullable=False);
    criteria2 = db.Column(db.Integer, nullable=False)
    criteria3 = db.Column(db.Integer, nullable=False);
    criteria4 = db.Column(db.Integer, nullable=False)
    member1_criteria1 = db.Column(db.Integer);
    member1_criteria2 = db.Column(db.Integer)
    member1_criteria3 = db.Column(db.Integer);
    member1_criteria4 = db.Column(db.Integer)
    member2_criteria1 = db.Column(db.Integer);
    member2_criteria2 = db.Column(db.Integer)
    member2_criteria3 = db.Column(db.Integer);
    member2_criteria4 = db.Column(db.Integer)
    guide_criteria1 = db.Column(db.Integer);
    guide_criteria2 = db.Column(db.Integer)
    guide_criteria3 = db.Column(db.Integer);
    guide_criteria4 = db.Column(db.Integer)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), nullable=False)


class SubmissionDeadline(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    deadline = db.Column(db.DateTime)