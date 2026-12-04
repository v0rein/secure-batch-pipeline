import subprocess
import sys


def run(cmd):
    return subprocess.call(cmd, shell=True)


run(sys.argv[1])
