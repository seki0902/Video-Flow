"""Local SQLite state for source revisions, masters, snapshots, deliveries and outbox.

Schema mirrors 附件/state.sql.  Every new connection must enable foreign keys.
File and remote operations must not hold a write transaction.
"""
import contextlib
import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS vf_source (
  source_id TEXT PRIMARY KEY NOT NULL,
  job_id TEXT NOT NULL,
  rev INTEGER NOT NULL CHECK(rev>0),
  manifest_sha256 TEXT NOT NULL,
  root_path TEXT NOT NULL UNIQUE,
  verified_us INTEGER NOT NULL,
  UNIQUE(job_id,rev)
);
CREATE TABLE IF NOT EXISTS vf_master (
  number INTEGER PRIMARY KEY AUTOINCREMENT,
  initial_source_id TEXT NOT NULL UNIQUE REFERENCES vf_source(source_id),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1))
);
CREATE TABLE IF NOT EXISTS vf_master_revision (
  number INTEGER NOT NULL REFERENCES vf_master(number),
  rev INTEGER NOT NULL CHECK(rev>0),
  source_id TEXT NOT NULL REFERENCES vf_source(source_id),
  manifest_sha256 TEXT NOT NULL,
  root_path TEXT NOT NULL UNIQUE,
  PRIMARY KEY(number,rev),
  UNIQUE(number,rev,source_id)
);
CREATE TABLE IF NOT EXISTS vf_snapshot (
  snapshot_id TEXT PRIMARY KEY NOT NULL,
  job_id TEXT NOT NULL,
  request_id TEXT NOT NULL,
  source_id TEXT NOT NULL REFERENCES vf_source(source_id),
  master_no INTEGER,
  master_rev INTEGER,
  snapshot_json TEXT NOT NULL,
  digest TEXT NOT NULL,
  record_id TEXT NOT NULL UNIQUE,
  UNIQUE(job_id,request_id,digest),
  CHECK((master_no IS NULL) = (master_rev IS NULL)),
  FOREIGN KEY(master_no,master_rev,source_id)
    REFERENCES vf_master_revision(number,rev,source_id)
);
CREATE TRIGGER IF NOT EXISTS vf_snapshot_frozen BEFORE UPDATE ON vf_snapshot
BEGIN
  SELECT RAISE(ABORT,'create a new snapshot');
END;
CREATE TABLE IF NOT EXISTS vf_decision (
  snapshot_id TEXT PRIMARY KEY NOT NULL REFERENCES vf_snapshot(snapshot_id),
  status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','REJECTED','SUPERSEDED')),
  reviewer_id TEXT,
  decided_us INTEGER,
  CHECK(status <> 'APPROVED' OR (reviewer_id IS NOT NULL AND decided_us IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS vf_run (
  job_id TEXT PRIMARY KEY NOT NULL,
  state TEXT NOT NULL,
  active_snapshot TEXT REFERENCES vf_snapshot(snapshot_id),
  retry_after_us INTEGER,
  error_code TEXT,
  revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS vf_delivery (
  delivery_key TEXT PRIMARY KEY NOT NULL,
  snapshot_id TEXT NOT NULL UNIQUE REFERENCES vf_snapshot(snapshot_id),
  target_path TEXT NOT NULL UNIQUE,
  version_no INTEGER NOT NULL CHECK(version_no>0),
  job_id TEXT NOT NULL REFERENCES vf_run(job_id),
  status TEXT NOT NULL CHECK(status IN ('STAGING','REGISTERED','VERIFIED','QUARANTINED')),
  UNIQUE(job_id,version_no)
);
CREATE TRIGGER IF NOT EXISTS vf_check_approval BEFORE INSERT ON vf_delivery
WHEN NOT EXISTS (
  SELECT 1 FROM vf_run r JOIN vf_snapshot s ON s.snapshot_id=r.active_snapshot
  JOIN vf_decision d ON s.snapshot_id=d.snapshot_id
  LEFT JOIN vf_master m ON s.master_no=m.number
  WHERE s.snapshot_id=NEW.snapshot_id AND r.job_id=NEW.job_id
    AND s.job_id=r.job_id AND d.status='APPROVED'
    AND (s.master_no IS NULL OR m.enabled=1)
)
BEGIN
  SELECT RAISE(ABORT,'no active approval');
END;
CREATE TABLE IF NOT EXISTS vf_outbox (
  delivery_key TEXT PRIMARY KEY NOT NULL REFERENCES vf_delivery(delivery_key),
  msg_uuid TEXT NOT NULL UNIQUE,
  payload_json TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  retry_after_us INTEGER,
  message_id TEXT
);
CREATE TRIGGER IF NOT EXISTS vf_check_verified BEFORE INSERT ON vf_outbox
WHEN NOT EXISTS (
  SELECT 1 FROM vf_delivery WHERE delivery_key=NEW.delivery_key AND status='VERIFIED'
)
BEGIN
  SELECT RAISE(ABORT,'unverified delivery');
END;
"""


def init(conn):
    """Create the vf_* tables on an existing connection."""
    conn.executescript(SCHEMA)


def connect(path):
    conn = sqlite3.connect(str(path), timeout=20, isolation_level=None)
    conn.execute('PRAGMA foreign_keys = ON')
    init(conn)
    return conn


@contextlib.contextmanager
def immediate(conn):
    """Write transaction helper; never wrap network or file operations."""
    owned = not conn.in_transaction
    if owned:
        conn.execute('BEGIN IMMEDIATE')
    try:
        yield conn
    except Exception:
        if owned:
            conn.execute('ROLLBACK')
        raise
    else:
        if owned:
            conn.execute('COMMIT')


def now_us():
    return int(time.time() * 1000000)


def register_source(conn, source_id, job_id, rev, manifest_sha256, root_path, verified_us=None):
    """Idempotently register a verified source revision."""
    if not source_id or type(rev) is not int or rev < 1 or not manifest_sha256 or not root_path:
        raise ValueError('来源修订参数无效')
    verified_us = now_us() if verified_us is None else int(verified_us)
    with immediate(conn):
        row = conn.execute('SELECT source_id,job_id,rev,manifest_sha256,root_path,verified_us '
                           'FROM vf_source WHERE source_id=?', (source_id,)).fetchone()
        if row:
            if (row[1], row[2], row[3], row[4]) != (job_id, rev, manifest_sha256, root_path):
                raise ValueError('来源修订标识冲突')
            return dict(zip(['source_id', 'job_id', 'rev', 'manifest_sha256',
                             'root_path', 'verified_us'], row))
        conn.execute('INSERT INTO vf_source VALUES(?,?,?,?,?,?)',
                     (source_id, job_id, rev, manifest_sha256, root_path, verified_us))
        return dict(source_id=source_id, job_id=job_id, rev=rev,
                    manifest_sha256=manifest_sha256, root_path=root_path, verified_us=verified_us)


def source_row(conn, source_id):
    cur = conn.execute('SELECT source_id,job_id,rev,manifest_sha256,root_path,verified_us '
                       'FROM vf_source WHERE source_id=?', (source_id,))
    row = cur.fetchone()
    if not row:
        raise ValueError('来源修订不存在 ' + str(source_id))
    return dict(zip(['source_id', 'job_id', 'rev', 'manifest_sha256', 'root_path', 'verified_us'], row))


def display_master(number):
    return f'{int(number):03d}'


def save_master(conn, source_id, *, master_no=None, root_path=None, manifest_sha256=None):
    """Freeze/update a master in one transaction.

    Repeated save of the same source revision returns the same (number, rev).
    Updating an existing master requires master_no and appends a new revision;
    old approvals keep pointing to the old revision.  Disabled masters reject
    new revisions.
    """
    with immediate(conn):
        src = conn.execute('SELECT source_id,manifest_sha256 FROM vf_source WHERE source_id=?',
                           (source_id,)).fetchone()
        if not src:
            raise ValueError('原稿修订尚未登记，不能入库')
        sha = manifest_sha256 or src[1]
        root_path = root_path or ('master://' + source_id)
        existing = conn.execute('SELECT number,rev FROM vf_master_revision WHERE source_id=?',
                                (source_id,)).fetchone()
        if existing and (master_no is None or int(master_no) == existing[0]):
            return dict(number=existing[0], rev=existing[1], display=display_master(existing[0]),
                        source_id=source_id, manifest_sha256=sha, root_path=root_path, reused=True)
        if master_no is None:
            cur = conn.execute('INSERT INTO vf_master(initial_source_id) VALUES(?)', (source_id,))
            number = cur.lastrowid
            rev = 1
            conn.execute('INSERT INTO vf_master_revision VALUES(?,?,?,?,?)',
                         (number, rev, source_id, sha, root_path))
        else:
            number = int(master_no)
            master = conn.execute('SELECT enabled FROM vf_master WHERE number=?', (number,)).fetchone()
            if not master:
                raise ValueError('母版不存在')
            if not master[0]:
                raise ValueError('母版已停用，禁止新写入')
            # Same source already on this master revision set returns idempotently.
            same = conn.execute('SELECT rev FROM vf_master_revision WHERE number=? AND source_id=?',
                                (number, source_id)).fetchone()
            if same:
                return dict(number=number, rev=same[0], display=display_master(number),
                            source_id=source_id, manifest_sha256=sha, root_path=root_path, reused=True)
            rev = conn.execute('SELECT COALESCE(MAX(rev),0)+1 FROM vf_master_revision WHERE number=?',
                               (number,)).fetchone()[0]
            conn.execute('INSERT INTO vf_master_revision VALUES(?,?,?,?,?)',
                         (number, rev, source_id, sha, root_path))
        return dict(number=number, rev=rev, display=display_master(number), source_id=source_id,
                    manifest_sha256=sha, root_path=root_path, reused=False)


def update_master_revision(conn, number, rev, root_path, manifest_sha256):
    with immediate(conn):
        cur = conn.execute('UPDATE vf_master_revision SET root_path=?,manifest_sha256=? '
                           'WHERE number=? AND rev=?', (root_path, manifest_sha256, int(number), int(rev)))
        if not cur.rowcount:
            raise ValueError('母版修订不存在')


def delete_master_revision(conn, number, rev, initial_source_id=None):
    """Rollback an uncommitted allocation when copying the master folder failed."""
    with immediate(conn):
        conn.execute('DELETE FROM vf_master_revision WHERE number=? AND rev=?', (int(number), int(rev)))
        row = conn.execute('SELECT initial_source_id FROM vf_master WHERE number=?', (int(number),)).fetchone()
        if row and (initial_source_id is None or row[0] == initial_source_id):
            left = conn.execute('SELECT COUNT(*) FROM vf_master_revision WHERE number=?', (int(number),)).fetchone()[0]
            if not left:
                conn.execute('DELETE FROM vf_master WHERE number=?', (int(number),))


def disable_master(conn, number):
    with immediate(conn):
        cur = conn.execute('UPDATE vf_master SET enabled=0 WHERE number=?', (int(number),))
        if not cur.rowcount:
            raise ValueError('母版不存在')


def enable_master(conn, number):
    with immediate(conn):
        cur = conn.execute('UPDATE vf_master SET enabled=1 WHERE number=?', (int(number),))
        if not cur.rowcount:
            raise ValueError('母版不存在')


def master_revision(conn, number, rev=None):
    rows = conn.execute('SELECT r.number,r.rev,r.source_id,r.manifest_sha256,r.root_path,m.enabled '
                        'FROM vf_master_revision r JOIN vf_master m ON m.number=r.number '
                        'WHERE r.number=? ORDER BY r.rev DESC', (int(number),)).fetchall()
    if not rows:
        raise ValueError('母版不存在')
    if rev is None:
        row = rows[0]
    else:
        row = next((r for r in rows if r[1] == int(rev)), None)
        if not row:
            raise ValueError('母版修订不存在')
    return dict(number=row[0], rev=row[1], display=display_master(row[0]), source_id=row[2],
                manifest_sha256=row[3], root_path=row[4], enabled=bool(row[5]))


def resolve_master_selector(conn, selector):
    """Explicit selection only: accept M001/001 and reuse the latest revision."""
    if not isinstance(selector, str):
        raise ValueError('母版编号无效')
    text = selector.strip().upper()
    if text.startswith('M'):
        text = text[1:]
    if not text.isdigit():
        raise ValueError('母版编号必须是明确数字，如 M001')
    number = int(text)
    if number <= 0:
        raise ValueError('母版编号无效')
    return master_revision(conn, number)


def create_snapshot(conn, snapshot_id, job_id, request_id, source_id, snapshot_obj, digest,
                    record_id, master_no=None, master_rev=None, state='PENDING'):
    if not snapshot_id or not job_id or not request_id or not digest or not record_id:
        raise ValueError('快照参数不完整')
    raw = json.dumps(snapshot_obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    with immediate(conn):
        conn.execute('INSERT INTO vf_snapshot VALUES(?,?,?,?,?,?,?,?,?)',
                     (snapshot_id, job_id, request_id, source_id, master_no, master_rev,
                      raw, digest, record_id))
        conn.execute('INSERT INTO vf_decision VALUES(?,?,?,?)', (snapshot_id, state, None, None))
        row = conn.execute('SELECT job_id,state,active_snapshot,revision FROM vf_run WHERE job_id=?',
                           (job_id,)).fetchone()
        if row:
            if row[2] and row[2] != snapshot_id:
                conn.execute("UPDATE vf_decision SET status='SUPERSEDED' "
                             "WHERE snapshot_id=? AND status IN ('PENDING','APPROVED')", (row[2],))
            conn.execute('UPDATE vf_run SET active_snapshot=?, revision=revision+1, state=? WHERE job_id=?',
                         (snapshot_id, state, job_id))
        else:
            conn.execute("INSERT INTO vf_run(job_id,state,active_snapshot,revision) VALUES(?,?,?,1)",
                         (job_id, state, snapshot_id))
    return snapshot_row(conn, snapshot_id)


def snapshot_row(conn, snapshot_id):
    row = conn.execute('SELECT snapshot_id,job_id,request_id,source_id,master_no,master_rev,'
                       'snapshot_json,digest,record_id FROM vf_snapshot WHERE snapshot_id=?',
                       (snapshot_id,)).fetchone()
    if not row:
        raise ValueError('快照不存在')
    return dict(snapshot_id=row[0], job_id=row[1], request_id=row[2], source_id=row[3],
                master_no=row[4], master_rev=row[5],
                snapshot=json.loads(row[6]), digest=row[7], record_id=row[8])


def set_decision(conn, snapshot_id, status, reviewer_id=None, decided_us=None):
    if status not in ('PENDING', 'APPROVED', 'REJECTED', 'SUPERSEDED'):
        raise ValueError('审批状态无效')
    if status == 'APPROVED' and (not reviewer_id or decided_us is None):
        raise ValueError('通过审批必须记录审核人和时间')
    with immediate(conn):
        cur = conn.execute('UPDATE vf_decision SET status=?,reviewer_id=?,decided_us=? WHERE snapshot_id=?',
                           (status, reviewer_id, decided_us, snapshot_id))
        if not cur.rowcount:
            raise ValueError('审批记录不存在')
    return decision_row(conn, snapshot_id)


def decision_row(conn, snapshot_id):
    row = conn.execute('SELECT snapshot_id,status,reviewer_id,decided_us FROM vf_decision WHERE snapshot_id=?',
                       (snapshot_id,)).fetchone()
    if not row:
        raise ValueError('审批记录不存在')
    return dict(snapshot_id=row[0], status=row[1], reviewer_id=row[2], decided_us=row[3])


def set_run(conn, job_id, state, active_snapshot=None, error_code=None, retry_after_us=None):
    with immediate(conn):
        row = conn.execute('SELECT revision FROM vf_run WHERE job_id=?', (job_id,)).fetchone()
        if row:
            if active_snapshot is not None:
                conn.execute('UPDATE vf_run SET state=?,active_snapshot=?,error_code=?,retry_after_us=? '
                             'WHERE job_id=?', (state, active_snapshot, error_code, retry_after_us, job_id))
            else:
                conn.execute('UPDATE vf_run SET state=?,error_code=?,retry_after_us=? WHERE job_id=?',
                             (state, error_code, retry_after_us, job_id))
        else:
            conn.execute('INSERT INTO vf_run(job_id,state,active_snapshot,error_code,retry_after_us,revision) '
                         'VALUES(?,?,?,?,?,0)', (job_id, state, active_snapshot, error_code, retry_after_us))


def run_row(conn, job_id):
    row = conn.execute('SELECT job_id,state,active_snapshot,retry_after_us,error_code,revision '
                       'FROM vf_run WHERE job_id=?', (job_id,)).fetchone()
    if not row:
        return None
    return dict(zip(['job_id', 'state', 'active_snapshot', 'retry_after_us', 'error_code', 'revision'], row))


def create_delivery(conn, delivery_key, snapshot_id, target_path, version_no, job_id, state='STAGING'):
    with immediate(conn):
        conn.execute('INSERT INTO vf_delivery VALUES(?,?,?,?,?,?)',
                     (delivery_key, snapshot_id, target_path, version_no, job_id, state))
        return delivery_row(conn, delivery_key)


def update_delivery(conn, delivery_key, status):
    with immediate(conn):
        cur = conn.execute('UPDATE vf_delivery SET status=? WHERE delivery_key=?', (status, delivery_key))
        if not cur.rowcount:
            raise ValueError('交付记录不存在')
    return delivery_row(conn, delivery_key)


def delivery_row(conn, delivery_key):
    cur = conn.execute('SELECT delivery_key,snapshot_id,target_path,version_no,job_id,status '
                       'FROM vf_delivery WHERE delivery_key=?', (delivery_key,))
    row = cur.fetchone()
    if not row:
        raise ValueError('交付记录不存在')
    return dict(zip(['delivery_key', 'snapshot_id', 'target_path', 'version_no', 'job_id', 'status'], row))


def next_version(conn, job_id):
    return conn.execute('SELECT COALESCE(MAX(version_no),0)+1 FROM vf_delivery WHERE job_id=?',
                        (job_id,)).fetchone()[0]


def enqueue_outbox(conn, delivery_key, msg_uuid, payload):
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    with immediate(conn):
        row = conn.execute('SELECT message_id FROM vf_outbox WHERE delivery_key=?', (delivery_key,)).fetchone()
        if row:
            return row[0]
        conn.execute('INSERT INTO vf_outbox(delivery_key,msg_uuid,payload_json) VALUES(?,?,?)',
                     (delivery_key, msg_uuid, raw))
    return None


def outbox_row(conn, delivery_key):
    row = conn.execute('SELECT delivery_key,msg_uuid,payload_json,attempts,retry_after_us,message_id '
                       'FROM vf_outbox WHERE delivery_key=?', (delivery_key,)).fetchone()
    if not row:
        return None
    return dict(delivery_key=row[0], msg_uuid=row[1], payload=json.loads(row[2]), attempts=row[3],
                retry_after_us=row[4], message_id=row[5])


def pending_outbox(conn, now=None):
    now = now_us() if now is None else int(now)
    rows = conn.execute('SELECT delivery_key FROM vf_outbox WHERE message_id IS NULL '
                        'AND (retry_after_us IS NULL OR retry_after_us<=?) ORDER BY rowid', (now,)).fetchall()
    return [outbox_row(conn, r[0]) for r in rows]


def mark_outbox_sent(conn, delivery_key, message_id):
    if not message_id:
        raise ValueError('未取得 message_id')
    with immediate(conn):
        conn.execute('UPDATE vf_outbox SET message_id=?, attempts=attempts+1, retry_after_us=NULL '
                     'WHERE delivery_key=?', (str(message_id), delivery_key))


def mark_outbox_failed(conn, delivery_key, retry_after_us):
    with immediate(conn):
        conn.execute('UPDATE vf_outbox SET attempts=attempts+1, retry_after_us=? WHERE delivery_key=?',
                     (int(retry_after_us), delivery_key))
