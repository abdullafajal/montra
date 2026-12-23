"""Keeps only the SHA-256 of each sign-in token. Everyone stays signed in."""
import hashlib

from django.db import migrations


def hash_tokens(apps, schema_editor):
    APIToken = apps.get_model("api", "APIToken")
    for pk, key in list(APIToken.objects.values_list("pk", "key")):
        APIToken.objects.filter(pk=pk).update(key=hashlib.sha256(key.encode()).hexdigest())


class Migration(migrations.Migration):
    dependencies = [("api", "0001_initial")]
    # Going back can't restore the tokens: people sign in again.
    operations = [migrations.RunPython(hash_tokens, migrations.RunPython.noop)]
