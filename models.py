from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    group_no = db.Column(db.String(50))
    project_title = db.Column(db.String(255))
    project_guide = db.Column(db.String(128))
    seat_no = db.Column(db.String(64), nullable=False, index=True)
    name = db.Column(db.String(128), nullable=False)

    evaluations = db.relationship("Evaluation", backref="student", lazy=True, cascade="all, delete-orphan")


class Evaluation(db.Model):
    __table_args__ = (
        db.UniqueConstraint('student_id', 'phase', 'review_no', name='uq_eval_student_phase_review'),
    )

    id = db.Column(db.Integer, primary_key=True)
    phase = db.Column(db.Integer, default=1, nullable=False)
    review_no = db.Column(db.Integer, default=1, nullable=False)

    total_marks = db.Column(db.Integer, nullable=False)

    criteria1 = db.Column(db.Integer, nullable=False)
    criteria2 = db.Column(db.Integer, nullable=False)
    criteria3 = db.Column(db.Integer, nullable=False)
    criteria4 = db.Column(db.Integer, nullable=False)

    member1_criteria1 = db.Column(db.Integer)
    member1_criteria2 = db.Column(db.Integer)
    member1_criteria3 = db.Column(db.Integer)
    member1_criteria4 = db.Column(db.Integer)

    member2_criteria1 = db.Column(db.Integer)
    member2_criteria2 = db.Column(db.Integer)
    member2_criteria3 = db.Column(db.Integer)
    member2_criteria4 = db.Column(db.Integer)

    guide_criteria1 = db.Column(db.Integer)
    guide_criteria2 = db.Column(db.Integer)
    guide_criteria3 = db.Column(db.Integer)
    guide_criteria4 = db.Column(db.Integer)

    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), nullable=False)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    email = db.Column(db.String(120), unique=True)
    password_hash = db.Column(db.String(200))
    role = db.Column(db.String(20))

    usn = db.Column(db.String(50))
    roll_number = db.Column(db.String(50))
    college_name = db.Column(db.String(150))
    state = db.Column(db.String(100))

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Project(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    student_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    filename = db.Column(db.String(200))

    upload_date = db.Column(db.DateTime, default=db.func.now())

    status = db.Column(db.String(20), default="Pending")

    feedback = db.Column(db.String(300))

    student = db.relationship("User", backref="projects")