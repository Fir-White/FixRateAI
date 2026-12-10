"""Dispatch real reminders only against verify_web's disposable loopback DB."""
from datetime import datetime
import json
import os
import sys
from types import SimpleNamespace

from sqlalchemy.engine import make_url
from app.db.session import make_engine,make_session_factory
from app.integration.configured_reminders import send_configured_reminders


def main():
    url=os.environ['FIXRATE_REMINDER_TEST_DB']
    parsed=make_url(url)
    if parsed.host!='127.0.0.1' or parsed.database!='fixrate_test_browser' or parsed.port is None:
        raise ValueError('Only the disposable verify_web database is allowed')
    engine=make_engine(url)
    try:
        app=SimpleNamespace(state=SimpleNamespace(factory=make_session_factory(engine)))
        count=send_configured_reminders(app,now=datetime.fromisoformat(sys.argv[1]))
        print(json.dumps(dict(delivered=count)))
    finally:engine.dispose()


if __name__=='__main__':main()
