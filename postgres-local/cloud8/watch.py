import investigation,os,time,logging
while True:
    try:investigation.tick(os.environ['PGDATABASE'])
    except Exception as exc:logging.error('research %s',type(exc).__name__)
    time.sleep(20)
