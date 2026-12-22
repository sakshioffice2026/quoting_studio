from datetime import datetime
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from ..extensions import db, login_manager


class UserRole:
    ADMIN        = 'admin'
    SALES        = 'sales'
    ENGINEER     = 'engineer'
    SURVEYOR     = 'surveyor'
    MANUFACTURER = 'manufacturer'
    LOGISTICS    = 'logistics'
    INSTALLER    = 'installer'
    ACCOUNTS     = 'accounts'
    SERVICE      = 'service'
    VENDOR       = 'vendor'
    MEMBER       = 'member'   # legacy value, treated as Sales
    CUSTOMER     = 'customer'  # PRD p.6 third role; separate portal login, not in ALL

    ALL = (ADMIN, SALES, ENGINEER, SURVEYOR, MANUFACTURER,
           LOGISTICS, INSTALLER, ACCOUNTS, SERVICE, VENDOR)

    LABELS = {
        ADMIN:        'Admin',
        SALES:        'Sales Person',
        ENGINEER:     'Engineer / Designer',
        SURVEYOR:     'Surveyor',
        MANUFACTURER: 'Manufacturer',
        LOGISTICS:    'Delivery / Logistics',
        INSTALLER:    'Installer',
        ACCOUNTS:     'Accounts',
        SERVICE:      'Service / AMC',
        VENDOR:       'Vendor',
        MEMBER:       'Sales Person',
        CUSTOMER:     'Customer',
    }

    _SALES = frozenset({
        'dashboard', 'leads', 'customers', 'quotations',
        'surveys', 'installations', 'calendar',
    })

    ACCESS = {
        SALES:        _SALES,
        MEMBER:       _SALES,
        ENGINEER:     frozenset({'dashboard', 'projects', 'surveys', 'calendar'}),
        SURVEYOR:     frozenset({'dashboard', 'surveys', 'calendar'}),
        MANUFACTURER: frozenset({'dashboard', 'manufacturing', 'calendar'}),
        LOGISTICS:    frozenset({'dashboard', 'delivery', 'calendar'}),
        INSTALLER:    frozenset({'dashboard', 'installations', 'calendar'}),
        ACCOUNTS:     frozenset({'dashboard', 'payments', 'quotations'}),
        SERVICE:      frozenset({'dashboard', 'amc', 'calendar'}),
        VENDOR:       frozenset({'dashboard'}),
        CUSTOMER:     frozenset(),
    }

class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id            = db.Column(db.Integer, primary_key=True)
    tenant_id     = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    email         = db.Column(db.String(200), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=True)
    full_name     = db.Column(db.String(150), nullable=False)
    role          = db.Column(db.String(20), default=UserRole.MEMBER, nullable=False)
    is_active     = db.Column(db.Boolean, default=True, nullable=False)
    created_at    = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    last_login    = db.Column(db.DateTime, nullable=True)
    # Notification preferences (PRD p.19/p.21); columns added via manual SQL
    notify_email  = db.Column(db.Boolean, nullable=False, default=True,  server_default='1')
    notify_sms    = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    # relationships
    created_projects = db.relationship(
        'Project', backref='creator', lazy='dynamic',
        foreign_keys='Project.created_by'
    )

    # ------------------------------------------------------------------ #
    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self) -> bool:
        return self.role == UserRole.ADMIN
      
    @property
    def role_label(self) -> str:
        return UserRole.LABELS.get(self.role, (self.role or '').title())

    def can(self, section: str) -> bool:
        if self.is_admin:
            return True
        return section in UserRole.ACCESS.get(self.role, ())
    @property
    def initials(self) -> str:
        parts = self.full_name.split()
        return ''.join(p[0].upper() for p in parts[:2])

    def __repr__(self):
        return f'<User {self.email}>'


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))
