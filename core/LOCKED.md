# Locked entries

Amounts, notes, places, budgets, savings and notifications are kept locked in the database (`core/locked.py`).
People don't have to do anything: signing in on a new phone or after a reinstall brings everything back.

- Each account has its own key: HMAC-SHA256(main key, `espere-account|<account number>`).
- The main key is `ENTRIES_KEY`, in `.env` on the server. **Without it nobody can read the entries again. Keep a copy
  in a password manager. Never put it on GitHub.**
- It protects against someone who gets the database or a backup of it. Whoever controls the whole server can still
  read entries. People who don't want that can turn on end-to-end encryption in the app (`vault/README.md`).
- Not locked: Split, names and emails, category names, and each entry's date, type, category and payment method.

## Turning it on
1. `git pull`, install the requirements (`cryptography` is new in the list), `python manage.py migrate`, Reload. Nothing is locked yet.
2. `python manage.py lock_entries --make-key`, and save the key it shows somewhere else too. Reload.
   From now on everything saved is locked.
3. `python manage.py lock_entries` locks what was there before. It first makes a copy, `before-lock.sqlite3`.
4. When the app shows everything, delete that copy and older backups: they are readable.

`lock_entries --status` counts; `lock_entries --undo` makes everything readable again (then remove the key from `.env`
and Reload). To change the key: `ENTRIES_KEY=new,old`, then Reload; keep the old one, because it still opens older entries.

## In code
A locked column can't be summed, filtered or changed with `update()`: that raises an error. Use `add_up`, `totals_by`
and `search`, and change values with `save()`.
