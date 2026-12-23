# The daily run: collect the website, download the CRM, then match them.
# It only reads and saves files here. Changes to the CRM still wait for a person in review.py
import os
import subprocess
import sys
from datetime import datetime

# Work in this folder, because a scheduler may start the script from somewhere else
os.chdir(os.path.dirname(os.path.abspath(__file__)))

print("Daily run:", datetime.now().strftime("%Y-%m-%d %H:%M"), flush=True)

# check=True stops the run if a step fails, so we never match against half-finished data
for script in ["scraper.py", "get_accounts.py", "match.py"]:
    subprocess.run([sys.executable, script], check=True)
