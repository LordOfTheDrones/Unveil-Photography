# The key that signs the app

A phone only updates an app when the new version is signed with the same key. Another key means removing the app
first, and that deletes the edits in it. So there is one key, for every branch.

- `unveil.keystore.locked`: the key, encrypted with a password (AES-256, 2,000,000 rounds of PBKDF2).
- The password is the repository secret `UNVEIL_KEY_PASSWORD`. GitHub never shows it again, so the owner keeps a
  copy in a password manager. Without the password, the key is gone.
- `key.sh`: locks and unlocks the key. It only accepts the key the app has been signed with since 1.28.

`.github/workflows/android.yml` unlocks it for each build and stops when that fails, rather than sign with another key.
A copy of the repository on GitHub signs with a key of its own, and so does a build on your own computer.

To change the password: `UNVEIL_KEY_PASSWORD=old bash key.sh unlock unveil.keystore.locked /tmp/key`, the same with
the new password and `lock /tmp/key unveil.keystore.locked`, change the secret, and delete `/tmp/key`. Old versions
of the locked file stay in the repository's history, and the old password still opens those.
