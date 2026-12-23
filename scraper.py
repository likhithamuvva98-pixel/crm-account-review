# Tools we need: requests downloads pages, BeautifulSoup searches them,
# and csv saves our results as a spreadsheet file
import csv
import re
import requests
from bs4 import BeautifulSoup

# The website's main address, saved once so we don't retype it
website = "https://analyst-assessment-production.up.railway.app"

# An empty list that will hold the link to every community
links = []

# The directory says "Page 1 of 3 · 34 communities listed". Read both numbers,
# so the script still works if Bellhaven adds a page or a community
first_page = requests.get(website + "/communities").text
page_count, listed = re.search(r"Page 1 of (\d+) · (\d+) communities", first_page).groups()

# PART 1: go through every directory page and save every community link
for number in range(1, int(page_count) + 1):
    response = requests.get(website + "/communities?page=" + str(number))
    page = BeautifulSoup(response.text, "html.parser")
    # Each community name is an h3 heading with a link inside it
    for heading in page.find_all("h3"):
        links.append(heading.a["href"])

print("Directory:", len(links))

# Stop if we did not collect as many as the directory says. A half-finished
# list would make real communities look closed
if len(links) != int(listed):
    raise SystemExit("Expected " + listed + " communities, so I stopped. Nothing was saved.")

# PART 2: check the home page for communities the directory missed
response = requests.get(website)
page = BeautifulSoup(response.text, "html.parser")
for a in page.find_all("a"):
    link = a["href"]
    # Keep it only if it is a community link we don't already have
    if link.startswith("/communities/") and link not in links:
        print("Only on the home page:", link)
        links.append(link)

# Should be 35, the number the home page says
print("Total:", len(links))

# PART 3: open every community's own page and read its details
communities = []

for link in links:
    response = requests.get(website + link)
    page = BeautifulSoup(response.text, "html.parser")

    # Store each label with its value, for example details["Phone"]
    details = {}
    for label in page.find_all("dt"):
        value = label.find_next_sibling("dd")
        details[label.text] = value.get_text(" | ")

    # Split "210 Orchard Lane | Maplewood, OH 44280" into four pieces
    street, city_line = details["Address"].split(" | ")
    city, state_and_zip = city_line.split(", ")
    state, zip_code = state_and_zip.split(" ")

    # One community becomes one row in our spreadsheet
    communities.append({
        "name": page.h1.text,
        "street": street,
        "city": city,
        "state": state,
        "zip": zip_code,
        "care": details["Care Offerings"],
        "administrator": details["Administrator"],
        "phone": details["Phone"],
        "url": website + link,
    })

# PART 4: save all the rows to a spreadsheet file
with open("communities.csv", "w", newline="") as file:
    writer = csv.DictWriter(file, fieldnames=communities[0].keys())
    writer.writeheader()
    writer.writerows(communities)

print("Saved", len(communities), "communities to communities.csv")
