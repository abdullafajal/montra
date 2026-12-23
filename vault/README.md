# End-to-end encryption

The app locks entries, budgets, savings and the person's own categories on the phone. This server keeps locked text
and never gets the key or the recovery code. It is optional and can't be turned off again.

## What the server still sees
Name, email, photo and currency; Split (friends must see it); how many locked items there are, their size (in steps
of 256 bytes) and when they change. Backups made before a person turned it on still hold their old readable entries.

It protects against anyone who can read this server or its database. It can't stop a server that is changed on
purpose from hiding items or giving back older ones; it can't make up items or swap one for another.

## Format, version 1
`b64` is base64url without padding. Locked text is `b64` of the bytes `1 | nonce (12) | text | tag (16)`: AES-256-GCM.

| What | How |
|---|---|
| Data key | 32 random bytes, kept in the phone's secure storage |
| `key_id` | 16 random bytes, `b64` |
| Key for one use | HMAC-SHA256(secret, `espere-vault-1\|<use>`) |
| Item | AES-GCM with use `items` of the data key, bound to `espere-vault-1\|<key_id>\|<uid>`; JSON filled with spaces to the next 256 bytes |
| Item JSON | `{"k": kind, "id": old id or none, "v": {...}}`; kinds `txn`, `cat`, `budget`, `saving`, `overall` |
| `uid` | random, or HMAC-SHA256 with use `names`, so sending the same thing twice keeps one |
| `proof` | use `proof` of the data key; the server keeps its SHA-256 and asks for it before the code changes |
| Recovery code | 16 random bytes + the first 12 bits of their SHA-256, 28 letters of `0123456789ABCDEFGHJKMNPQRSTVWXYZ` |
| `wrapped_key` | the data key, AES-GCM with use `recovery` of the code's 16 bytes, bound to `espere-vault-1\|key\|<key_id>` |

The code holds 128 random bits, so it needs no slow password hashing.

## Calls (`/api/vault/`, signed in)
`GET ""` status · `GET plain/` everything still readable · `POST setup/` · `GET`/`POST items/` ·
`PUT`/`DELETE items/<id>/` · `POST activate/` · `PUT key/` new recovery code · `POST erase/` start again with nothing.

Turning on: `plain/` → `setup/` → `items/` → `activate/` with the stamp from `plain/`. Only `activate/` deletes the
readable entries, and only if nothing changed and everything arrived. After that the other endpoints answer 403 with
`code: "encrypted"`, web pages show a locked page, and saving a readable entry raises `Locked` (`guard.py`).
