-- Provision accounts and document grants only from the existing authenticated library.
-- Only the operator can arm a verified release. No row means no automatic takeover.
CREATE TABLE continuity_state (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1), release TEXT NOT NULL,
  mode TEXT NOT NULL CHECK(mode IN ('prepared','refreshing','stale','cloud','paused')), valid_until INTEGER NOT NULL,
  catalogue_stamp TEXT NOT NULL DEFAULT '',
  epoch TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 0,
  pending INTEGER NOT NULL DEFAULT 0 CHECK(pending>=0), covered INTEGER NOT NULL DEFAULT 0,
  healthy INTEGER NOT NULL DEFAULT 0, fingerprint TEXT NOT NULL DEFAULT '', payload TEXT
);
CREATE TABLE catalogue (path TEXT PRIMARY KEY, digest TEXT NOT NULL, mime TEXT NOT NULL);
CREATE TABLE identities (
  actor TEXT PRIMARY KEY, generation INTEGER NOT NULL, handle TEXT UNIQUE NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1, profile TEXT, policy TEXT, shelf TEXT
);
CREATE TABLE reader_logins (
  alias TEXT PRIMARY KEY, actor TEXT NOT NULL REFERENCES identities(actor), policy TEXT NOT NULL,
  salt TEXT NOT NULL, kdf TEXT NOT NULL, iterations INTEGER NOT NULL, sealed TEXT NOT NULL
);
CREATE TABLE login_limits (key TEXT PRIMARY KEY, attempts INTEGER NOT NULL, expires INTEGER NOT NULL);
CREATE INDEX login_limits_expiry ON login_limits(expires);
CREATE TABLE credentials (
  id TEXT PRIMARY KEY, actor TEXT NOT NULL REFERENCES identities(actor), generation INTEGER NOT NULL,
  public_key BLOB NOT NULL, counter INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
  proof TEXT UNIQUE NOT NULL
);
CREATE TABLE sessions (
  access_hash TEXT PRIMARY KEY, refresh_hash TEXT UNIQUE, actor TEXT NOT NULL REFERENCES identities(actor),
  generation INTEGER NOT NULL, credential TEXT REFERENCES credentials(id), expires INTEGER NOT NULL,
  renew_until INTEGER NOT NULL, remember INTEGER NOT NULL, password_policy TEXT
);
CREATE INDEX session_expiry ON sessions(renew_until);
CREATE TABLE challenges (
  flow TEXT PRIMARY KEY, kind TEXT NOT NULL, challenge TEXT NOT NULL, proof TEXT,
  expires INTEGER NOT NULL, source TEXT NOT NULL
);
CREATE INDEX challenge_expiry ON challenges(expires);
CREATE INDEX challenge_source ON challenges(source,expires);
CREATE TABLE grants (
  actor TEXT NOT NULL REFERENCES identities(actor), generation INTEGER NOT NULL,
  asset TEXT NOT NULL, document TEXT NOT NULL, work_id TEXT NOT NULL, edition TEXT NOT NULL,
  can_read INTEGER NOT NULL DEFAULT 0, can_note INTEGER NOT NULL DEFAULT 0, can_edit INTEGER NOT NULL DEFAULT 0,
  expires INTEGER NOT NULL, disabled INTEGER NOT NULL DEFAULT 0, history TEXT,
  source_key TEXT, workspace_key TEXT, managed INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (actor,asset)
);
CREATE TABLE prior_notes (
  note_id TEXT PRIMARY KEY, actor TEXT NOT NULL, asset TEXT NOT NULL, history TEXT NOT NULL,
  FOREIGN KEY (actor,asset) REFERENCES grants(actor,asset) ON DELETE CASCADE
);
CREATE INDEX prior_owner ON prior_notes(actor,asset,history);
CREATE VIEW active_sessions AS
  SELECT s.*,i.shelf FROM sessions s JOIN identities i ON i.actor=s.actor AND i.generation=s.generation
  LEFT JOIN credentials c ON c.id=s.credential AND c.actor=s.actor AND c.generation=s.generation
  WHERE i.enabled=1 AND (s.credential IS NULL OR c.enabled=1) AND s.renew_until>unixepoch()
  AND (s.password_policy IS NULL OR (s.password_policy=i.policy AND EXISTS
    (SELECT 1 FROM continuity_state WHERE mode='cloud' AND valid_until>unixepoch())));
CREATE VIEW active_grants AS
  SELECT s.access_hash AS session_hash,g.actor,g.generation,g.asset,g.document,g.work_id,g.edition,
    g.can_read,g.can_note,g.can_edit,g.disabled,CASE WHEN g.managed THEN s.shelf ELSE g.history END AS history,
    g.source_key,g.workspace_key,
    CASE WHEN g.managed THEN c.valid_until ELSE g.expires END AS expires,
    CASE WHEN g.managed THEN c.epoch ELSE '' END AS epoch
  FROM active_sessions s JOIN grants g ON s.actor=g.actor AND s.generation=g.generation
  LEFT JOIN continuity_state c ON c.singleton=1
  WHERE s.expires>unixepoch() AND ((g.managed=1 AND c.mode='cloud' AND c.epoch<>'')
      OR (g.managed=0 AND c.singleton IS NULL));
CREATE TABLE journal (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  actor TEXT NOT NULL, operation TEXT NOT NULL UNIQUE,
  series TEXT NOT NULL, parent TEXT NOT NULL, created TEXT NOT NULL, sealed BLOB NOT NULL,
  epoch TEXT NOT NULL DEFAULT '', UNIQUE(epoch,series,parent)
);
CREATE INDEX by_series ON journal(series,seq);
CREATE INDEX by_actor ON journal(actor,epoch,series,seq);
CREATE VIEW pending_journal AS SELECT * FROM journal
  WHERE seq>COALESCE((SELECT covered FROM continuity_state WHERE singleton=1),0);
