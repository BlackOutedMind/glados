#!/data/data/com.termux/files/usr/bin/sh
# Open the Ava app after a reboot, because it can't start by itself. Termux:Boot runs this, see README.md.
sleep 20   # let the phone settle after it's unlocked
am start -n com.example.ava/.MainActivity
