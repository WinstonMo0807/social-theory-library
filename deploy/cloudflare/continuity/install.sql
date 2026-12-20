-- Apply this trigger after schema.sql. One guarded UPDATE installs the complete release.
CREATE TRIGGER install_snapshot AFTER UPDATE OF epoch ON continuity_state
WHEN NEW.epoch<>OLD.epoch
BEGIN
  SELECT CASE WHEN NEW.payload IS NULL OR json_extract(NEW.payload,'$.epoch') IS NOT NEW.epoch
    OR NEW.pending<>0 OR NEW.covered<>COALESCE((SELECT MAX(seq) FROM journal),0)
    THEN RAISE(ABORT,'incomplete snapshot') END;
  DELETE FROM challenges;
  DELETE FROM sessions;
  UPDATE identities SET enabled=0 WHERE enabled=1 AND actor NOT IN
    (SELECT key FROM json_each(NEW.payload,'$.users'));
  INSERT INTO identities(actor,generation,handle,enabled,profile,policy,shelf)
    SELECT key,json_extract(value,'$.generation'),lower(hex(randomblob(32))),1,
      json_extract(value,'$.profile'),json_extract(value,'$.policy'),json_extract(value,'$.shelf')
    FROM json_each(NEW.payload,'$.users') WHERE true
    ON CONFLICT(actor) DO UPDATE SET generation=excluded.generation,enabled=1,
      profile=excluded.profile,policy=excluded.policy,shelf=excluded.shelf
    WHERE enabled=0 OR policy IS NOT excluded.policy OR generation<>excluded.generation OR shelf IS NOT excluded.shelf;
  DELETE FROM reader_logins WHERE actor NOT IN (SELECT key FROM json_each(NEW.payload,'$.logins'))
    OR NOT EXISTS(SELECT 1 FROM identities i WHERE i.actor=reader_logins.actor AND i.policy=reader_logins.policy);
  INSERT INTO reader_logins(alias,actor,policy,salt,kdf,iterations,sealed)
    SELECT a.value,i.actor,i.policy,l.value->>'$.salt',l.value->>'$.kdf',l.value->>'$.iterations',l.value->>'$.sealed'
    FROM json_each(NEW.payload,'$.logins') l, json_each(l.value,'$.aliases') a
    JOIN identities i ON i.actor=l.key WHERE i.enabled=1 ON CONFLICT(alias) DO NOTHING;
  UPDATE credentials SET enabled=0 WHERE enabled=1 AND NOT EXISTS
    (SELECT 1 FROM identities i WHERE i.actor=credentials.actor AND i.generation=credentials.generation AND i.enabled=1);
  -- Keep unchanged grants and note links in place. D1 bills rows and index writes.
  DELETE FROM grants WHERE (actor,asset) NOT IN (
    SELECT value->>'$.actor',value->>'$.asset' FROM json_each(NEW.payload,'$.grants'));
  INSERT INTO grants(actor,generation,asset,document,work_id,edition,can_read,can_note,can_edit,expires,history,source_key,workspace_key,managed)
    SELECT g.value->>'$.actor',i.generation,g.value->>'$.asset',g.value->>'$.document',g.value->>'$.work',
      g.value->>'$.edition',1,g.value->>'$.note',g.value->>'$.edit',0,
      NULL,g.value->>'$.source',g.value->>'$.workspace',1
    FROM json_each(NEW.payload,'$.grants') g JOIN identities i ON i.actor=g.value->>'$.actor' AND i.enabled=1
    WHERE true ON CONFLICT(actor,asset) DO UPDATE SET
      generation=excluded.generation, document=excluded.document, work_id=excluded.work_id,
      edition=excluded.edition, can_read=1, can_note=excluded.can_note, can_edit=excluded.can_edit,
      disabled=0, history=excluded.history, source_key=excluded.source_key, workspace_key=excluded.workspace_key, managed=1
    WHERE managed=0 OR disabled=1 OR can_read=0 OR
      (generation,document,work_id,edition,can_note,can_edit,history,source_key,workspace_key) IS NOT
      (excluded.generation,excluded.document,excluded.work_id,excluded.edition,excluded.can_note,excluded.can_edit,
       excluded.history,excluded.source_key,excluded.workspace_key);
  SELECT CASE WHEN (SELECT count(*) FROM grants)<>json_array_length(NEW.payload,'$.grants')
    THEN RAISE(ABORT,'unverified grants') END;
  SELECT CASE WHEN EXISTS(SELECT 1 FROM grants g JOIN identities i ON i.actor=g.actor
    WHERE g.managed=1 AND (i.shelf IS NULL OR length(i.shelf)<>64))
    THEN RAISE(ABORT,'incomplete shelf') END;
  DELETE FROM catalogue WHERE path NOT IN (SELECT key FROM json_each(NEW.payload,'$.public'));
  INSERT INTO catalogue(path,digest,mime)
    SELECT key,value->>'$.hash',value->>'$.type' FROM json_each(NEW.payload,'$.public') WHERE true
    ON CONFLICT(path) DO UPDATE SET digest=excluded.digest,mime=excluded.mime
    WHERE digest<>excluded.digest OR mime<>excluded.mime;
  UPDATE continuity_state SET payload=NULL WHERE singleton=1;
END;
