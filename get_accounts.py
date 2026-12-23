# Tools we need: requests talks to the CRM, csv saves the results
import csv
import requests

# The address of the CRM's API (the door that programs use)
api = "https://analyst-assessment-production.up.railway.app/api/v1"

# Read the secret token from its own file, so it never appears in our code
token = open("token.txt").read().strip()

# The CRM checks this on every request, like showing an ID badge
headers = {"Authorization": "Bearer " + token}

# An empty list that will hold every CRM account
accounts = []

# The CRM sends 50 accounts at a time, so keep asking until we have them all
page_number = 1
while True:
    response = requests.get(api + "/accounts?page_size=50&page=" + str(page_number), headers=headers)
    # Stop with an error if the CRM refused, for example because of a wrong token
    response.raise_for_status()
    result = response.json()
    accounts.extend(result["data"])

    # Stop when this page was empty or we have the full total
    if not result["data"] or len(accounts) >= result["total"]:
        break
    page_number = page_number + 1

print("CRM says it has:", result["total"])
print("We downloaded:", len(accounts))

# Save every account to a spreadsheet file
with open("accounts.csv", "w", newline="") as file:
    writer = csv.DictWriter(file, fieldnames=accounts[0].keys())
    writer.writeheader()
    writer.writerows(accounts)

print("Saved", len(accounts), "accounts to accounts.csv")
