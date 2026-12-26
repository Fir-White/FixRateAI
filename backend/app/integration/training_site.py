from uuid import uuid4
from sqlalchemy import text
from app.security.sessions import hash_password


def prepare_school(engine,password):
    """Provision a new isolated school only. Never convert a site or reuse a login."""
    with engine.begin() as db:
        db.execute(text("""INSERT INTO maintenance_types(code,name)
            VALUES ('DEMO-TO1','ТО1'),('DEMO-TO2','ТО2') ON CONFLICT(code) DO NOTHING"""))
        site=db.scalar(text("INSERT INTO sites(name,is_training) VALUES ('Основной объект ТО',true) RETURNING site_id"))
        digest=hash_password(password)
        for slot in range(4):
            args=dict(site=site,user=uuid4(),slot=slot,role="technician" if slot else "chief_engineer",
                      email=f"school-{slot}@example.test",name=f"Сотрудник {slot}" if slot else "Главный инженер",digest=digest)
            db.execute(text("INSERT INTO users(user_id,full_name,email,password_hash) VALUES (:user,:name,:email,:digest)"),args)
            db.execute(text("INSERT INTO site_memberships(site_id,user_id,role) VALUES (:site,:user,:role)"),args)
            if slot:
                db.execute(text("INSERT INTO training_site_workers(site_id,slot,user_id) VALUES (:site,:slot,:user)"),args)
