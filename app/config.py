
import os
from datetime import timedelta

basedir = os.path.abspath(os.path.dirname(__file__))


class Config:
    # Quote tax rate as a fraction, e.g. 0.18. PRD p.13 specifies no tax.
    DEFAULT_TAX_RATE = os.environ.get('DEFAULT_TAX_RATE', '0')

    SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-secret-change-in-production')
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        'DATABASE_URL',
        'mysql+pymysql://root:password@localhost/quoting_studio'
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_recycle': 300,
        'pool_pre_ping': True,
    }
    UPLOAD_FOLDER = os.path.join(basedir, 'uploads')
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024   # 16 MB
    PERMANENT_SESSION_LIFETIME = timedelta(days=30)
    WTF_CSRF_ENABLED = True

    # Provider-agnostic SMTP configuration.
    MAIL_SERVER = os.environ.get('MAIL_SERVER')
    MAIL_PORT = int(os.environ.get('MAIL_PORT', '587'))
    MAIL_USE_TLS = os.environ.get('MAIL_USE_TLS', 'true').strip().lower() in {
        '1', 'true', 'yes', 'on'
    }
    MAIL_USE_SSL = os.environ.get('MAIL_USE_SSL', 'false').strip().lower() in {
        '1', 'true', 'yes', 'on'
    }
    MAIL_USERNAME = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER')
    MAIL_SUPPRESS_SEND = os.environ.get(
        'MAIL_SUPPRESS_SEND', 'false'
    ).strip().lower() in {'1', 'true', 'yes', 'on'}
    SKIP_SIGNOFF_OTP = os.environ.get(
        'SKIP_SIGNOFF_OTP', 'false'
    ).strip().lower() in {'1', 'true', 'yes', 'on'}


class DevelopmentConfig(Config):
    DEBUG = True
    SQLALCHEMY_ECHO = False  # flip to True to log SQL


class ProductionConfig(Config):
    DEBUG = False
    WTF_CSRF_ENABLED = True


config = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'default': DevelopmentConfig,
}



