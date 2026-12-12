#!/usr/bin/env python3
"""Test sériovej linky k Arduinu (CH340), 115200 Bd, koniec riadka \\n.
POZOR: otvorenie portu Arduino reštartuje a firmvér po 3 s spustí demo A (prudké pohyby!).
Pred spustením odpoj napájanie serv alebo zaisti voľný priestor okolo hlavy.
Použitie: serial_test.py [--port /dev/hlava-arduino] [--center]
"""
import argparse, time
import serial

p = argparse.ArgumentParser()
p.add_argument("--port", default="/dev/hlava-arduino")
p.add_argument("--center", action="store_true", help="po ? pošli aj C")
a = p.parse_args()

with serial.Serial(a.port, 115200, timeout=1) as s:
    time.sleep(2.5)  # Arduino sa po otvorení portu reštartuje
    s.reset_input_buffer()
    cmds = ["?"] + (["C"] if a.center else [])
    for c in cmds:
        s.write((c + "\n").encode())
        print(">>", c)
        end = time.time() + 2
        while time.time() < end:
            line = s.readline().decode(errors="replace").rstrip()
            if line:
                print("<<", line)
