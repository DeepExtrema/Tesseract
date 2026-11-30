# Deploying the sync server (Oracle Always Free)

## 1. Accounts (human)

- Oracle Cloud: https://signup.cloud.oracle.com — free tier, card required
  for identity but not charged. Pick a home region close to you.
- DuckDNS: https://www.duckdns.org — sign in, create a subdomain
  (e.g. `<your-subdomain>`), note the token.

## 2. Provision the VM (human, Oracle console)

- Compute → Instances → Create instance
- Image: Ubuntu 24.04. Shape: Ampere A1 Flex (Always Free): 2 OCPU, 12 GB.
- Add your SSH public key. Create.
- Networking: in the instance's subnet security list, add ingress rules for
  TCP 80 and 443 from 0.0.0.0/0. (22 is open by default.)
- Note the public IP. In DuckDNS, point your subdomain at it.

## 3. Install Docker (SSH into the VM)

    sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2
    sudo usermod -aG docker $USER && newgrp docker
    # Oracle Ubuntu images ship restrictive iptables; open the ports:
    sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT
    sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT
    sudo apt-get install -y iptables-persistent && sudo netfilter-persistent save

## 4. Deploy the stack

    # copy the server/ directory to the VM as a plain folder (scp, or
    # `git archive` from a clone), outside any git checkout, then:
    cd server
    cp .env.example .env && chmod 600 .env && nano .env   # fill every value
    docker compose up -d

`docker compose` refuses to start while a value in `.env` is empty. The
admin account in `.env` is the CouchDB *server* admin: it can read and
delete every database and change the server's config. Keep it on the VM;
no device ever stores it.

Deploy from a copy, not from inside a git checkout: CouchDB may write the
server admin's password hash and its cookie secret into
`couchdb-config/local.ini`, which the stack mounts read-write (not verified
on a running server). Never commit that file after a deploy.

## 5. Verify, create the database and the device account (on the VM)

Admin calls go to CouchDB on the VM's loopback port, not through the public
hostname:

    docker compose ps                    # all three services Up
    source .env
    curl -u "$COUCHDB_USER:$COUCHDB_PASSWORD" http://127.0.0.1:5984/_up
    # expect: {"status":"ok"}

Create the LiveSync database:

    curl -u "$COUCHDB_USER:$COUCHDB_PASSWORD" -X PUT http://127.0.0.1:5984/tesseract
    # expect: {"ok":true}

Create one account for your devices that can reach only this database. It is
not a server admin, so a lost laptop or a leaked Setup URI exposes this one
database, not the server:

    DEVICE_USER=livesync
    DEVICE_PASS=$(openssl rand -base64 32); echo "$DEVICE_PASS"   # store it in your password manager
    curl -u "$COUCHDB_USER:$COUCHDB_PASSWORD" -X PUT \
      http://127.0.0.1:5984/_users/org.couchdb.user:$DEVICE_USER \
      -H 'Content-Type: application/json' \
      -d "{\"name\":\"$DEVICE_USER\",\"password\":\"$DEVICE_PASS\",\"roles\":[],\"type\":\"user\"}"
    curl -u "$COUCHDB_USER:$COUCHDB_PASSWORD" -X PUT \
      http://127.0.0.1:5984/tesseract/_security \
      -H 'Content-Type: application/json' \
      -d "{\"admins\":{\"names\":[\"$DEVICE_USER\"],\"roles\":[]},\"members\":{\"names\":[\"$DEVICE_USER\"],\"roles\":[]}}"
    # expect: {"ok":true} twice
    curl -s -o /dev/null -w '%{http_code}\n' -u "$DEVICE_USER:$DEVICE_PASS" https://$DOMAIN/_node/_local/_config
    # expect: 403

Give devices this account (`livesync`), never the server admin. The account
is an admin of the `tesseract` database only, which is what LiveSync's
maintainer documents for a database-specific account: it can Join/Fetch and
sync ([obsidian-livesync#1286](https://github.com/vrtmrz/obsidian-livesync/issues/1286)).
LiveSync's **Rebuild** deletes and recreates the remote database and needs
the server admin; to rebuild, delete and recreate `tesseract` on the VM with
the commands above, then use Join/Fetch on the devices.

What the proxy blocks: `server/Caddyfile` answers 403 for exactly these
paths: `/_utils` and `/_utils/*` (Fauxton, CouchDB's admin web UI), `/_node`
and `/_node/*`, `/_config` and `/_config/*`, and `/_all_dbs` and
`/_all_dbs/*`. CouchDB serves those to server admins only (`_all_dbs` since
CouchDB 3.0, `admin_only_all_dbs`), so the device account above never needs
them. Every other path passes to CouchDB, including other admin endpoints
such as `/_session`, `/_replicate` and `/_cluster_setup`, so the server admin
account still works from the internet on those: keep its password long and
random (`openssl rand -base64 32`, as `.env.example` says). The cost:
LiveSync's "Detect and Fix CouchDB issues" check and
Fauxton work only from the VM. `server/couchdb-config/local.ini` already sets
what that check would fix. For Fauxton, tunnel the loopback port:
`ssh -L 5984:127.0.0.1:5984 <vm>`, then open `http://127.0.0.1:5984/_utils`.

## 6. Set up LiveSync with encryption on (each device, before the first sync)

By default LiveSync does not hide note paths, and encryption is a choice
during setup, not a default the server enforces. Without it, the server, its
disk snapshots and any backup of it hold:

- with **no** End-to-End Encryption: the full text of every note and its path;
- with End-to-End Encryption but **no** path obfuscation: every note path
  (titles and folder names, which in a personal vault often name people,
  employers or health matters), plus sizes and edit times.

On the first device:

1. In LiveSync's onboarding, choose the path for adding a device to an
   existing synchronisation setup (Join / Fetch), even on this first
   device: step 5 already created the database, and the new-setup path runs
   Rebuild, which needs the server admin and fails with 401 for the device
   account. At the End-to-End Encryption step, enable
   `End-to-End Encryption` with a strong passphrase and enable
   `Obfuscate Properties`.
2. Enter the server URL `https://<your-subdomain>.duckdns.org`, the database
   `tesseract`, and the device account from step 5.
3. Before the first sync, open Settings → Self-hosted LiveSync →
   Privacy & Encryption and confirm that `End-to-End Encryption` and
   `Path Obfuscation` are both on. LiveSync's settings guide says: "In
   default, the path of the file is not obfuscated"
   ([settings.md](https://github.com/vrtmrz/obsidian-livesync/blob/main/docs/settings.md)).

Add every other device with a Setup URI generated on the first one, so it
inherits these settings.

> **WARNING — E2E passphrase:** LiveSync's end-to-end encryption passphrase is
> set once during LiveSync setup and stored ONLY in your password manager. If
> it is lost, every synced copy in CouchDB is permanently unreadable — the
> server cannot recover it. The markdown vault on your machines remains the
> system of record; CouchDB is a relay, not a backup.

## Maintenance

- Updates: the images are pinned by digest in `docker-compose.yml`, so
  `docker compose pull` changes nothing until you replace a digest. To
  update, look up the tag's current digest, replace it, then
  `docker compose pull && docker compose up -d`.
- Admin credentials are set only on FIRST initialization of the
  `couchdb-data` volume. Editing `.env` later does nothing — to change the
  password afterwards use CouchDB's config API from the VM
  (`curl -u ... -X PUT http://127.0.0.1:5984/_node/_local/_config/admins/<user> -d '"<new password>"'`),
  then update `.env` to match.
- Backups: snapshot the VM's boot volume in the Oracle console, or copy the
  CouchDB data with the stack's own volume (run from the `server/` folder,
  whatever it is called; CouchDB's files are append-only, so this is safe
  while it runs). The archive goes to `~/backups`, outside the checkout:

      mkdir -p ~/backups
      docker compose run --rm --no-deps -v "$HOME/backups:/b" couchdb \
        tar czf /b/couch-$(date +%F).tgz -C /opt/couchdb/data .
      tar tzf ~/backups/couch-$(date +%F).tgz | grep -c '\.couch$'   # must be > 0

  The archive is owned by root and holds the database (encrypted note
  content only if step 6 was followed). Keep it off shared storage.
- Restore (replaces the current data):

      docker compose stop couchdb
      docker compose run --rm --no-deps -v "$HOME/backups:/b" couchdb sh -c \
        'find /opt/couchdb/data -mindepth 1 -delete && tar xzf /b/couch-YYYY-MM-DD.tgz -C /opt/couchdb/data && chown -R couchdb:couchdb /opt/couchdb/data'
      docker compose start couchdb
      curl -u "$COUCHDB_USER:$COUCHDB_PASSWORD" http://127.0.0.1:5984/_all_dbs   # lists tesseract
