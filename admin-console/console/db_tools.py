"""python -m console.db_tools migrate|project|check (secrets only from environment)."""
import argparse
import json
import time

from console.database import Database,DatabaseUnavailable


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['migrate','project','check'])
    parser.add_argument('--watch',action='store_true')
    parser.add_argument('--interval',type=float,default=3)
    args=parser.parse_args()
    if not 1<=args.interval<=60:
        parser.error('interval must be 1..60 seconds')
    db=Database()
    if args.command=='migrate':
        print('Console migrations through 002: '+('APPLIED' if db.migrate() else 'ALREADY_APPLIED'))
        return
    db.check()
    if args.command=='check':
        print('Console DB: READY')
        return
    from console.projection import project
    while True:
        cursor=None; totals={'selected':0,'decisions':0,'statuses':0,'errors':0}
        try:
            while True:
                stats=project(db,after=cursor)
                for key in totals: totals[key]+=stats[key]
                if stats['selected']<100: break
                cursor=stats['after']
            if totals['selected'] or not args.watch:
                print(json.dumps(totals),flush=True)
            if totals['errors'] and not args.watch:
                raise SystemExit('Projection failed for some records; no fabricated decisions were inserted')
        except DatabaseUnavailable:
            if not args.watch: raise
            print('Projection DB unavailable; retrying, Runtime remains authoritative',flush=True)
        if not args.watch: return
        time.sleep(args.interval)


if __name__=='__main__':
    main()
