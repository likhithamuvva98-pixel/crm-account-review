# csv reads our two spreadsheet files, json saves the list of fixes
import csv
import json

# Load both lists. Each row becomes a dictionary, like row["name"]
communities = list(csv.DictReader(open("communities.csv")))
accounts = list(csv.DictReader(open("accounts.csv")))

# Find Bellhaven's own account, because its ID is the correct parent_id
for account in accounts:
    if account["name"] == "Bellhaven Senior Living (Parent Account)":
        bellhaven_id = account["account_id"]

# Skip accounts that were already dealt with: known duplicates and old linked accounts
accounts = [a for a in accounts if not a["duplicate_of_account"] and not a["chow_current_account"]]

# Long words and their short forms, so "Road" and "Rd" count as the same
short_forms = {
    "street": "st", "road": "rd", "avenue": "ave", "boulevard": "blvd",
    "drive": "dr", "lane": "ln", "pike": "pk",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
}

# Website words on the left, the CRM's words for the same care on the right
care_words = {
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
}


# ---------- SMALL HELPERS ----------

# Turn "199 Barks Road West" into "199 barks rd w"
def clean_street(street):
    words = street.lower().replace(".", "").split()
    return " ".join(short_forms.get(word, word) for word in words)


# Decide if a CRM account is the same place as a website community
def is_match(community, account):
    same_city = (community["city"] == account["billing_city"]
                 and community["state"] == account["billing_state"])
    same_street = clean_street(community["street"]) == clean_street(account["billing_street"])
    same_name = community["name"] == account["name"]
    # It must be in the same city, and share the street or the exact name
    return same_city and (same_street or same_name)


# Give each duplicate points. The account with the most points is the one we keep
def points(community, account):
    total = 0
    # Already under the right parent: the strongest clue
    if account["parent_id"] == bellhaven_id:
        total = total + 4
    # The CRM phone is the same as the phone on the website
    if account["phone"] == community["phone"]:
        total = total + 2
    # Bellhaven's About page says the whole Harborview group joined in 2025
    if account["parent_name"].startswith("Harborview"):
        total = total + 1
    return total


# THE BILLING RULE: revenue AND an unpaid balance means the parent must not change
def must_keep_parent(account):
    return float(account["lifetime_revenue"]) > 0 and float(account["outstanding_ar"]) > 0


# Build the details of a brand new CRM account from a website community
def new_account(community, note):
    # If a community offers two kinds of care, use the first one
    first_care = community["care"].split(" | ")[0]
    return {
        "name": community["name"],
        "parent_id": bellhaven_id,
        "billing_street": community["street"],
        "billing_city": community["city"],
        "billing_state": community["state"],
        "billing_zip": community["zip"],
        "care_type": care_words[first_care],
        "phone": community["phone"],
        "status": "Active",
        "note": note,
    }


# Add our note after any note that is already there, so we never erase one
def add_note(account, text):
    if account["note"]:
        return account["note"] + " | " + text
    return text


# Every suggested fix goes in this list. Nothing is changed in the CRM here
fixes = []


# Save one suggestion, with the records that support it as evidence.
# "check" is a warning shown to the reviewer when a fix needs a closer look
def suggest(fix_type, name, reason, changes, community=None, account=None, check=""):
    fixes.append({
        "type": fix_type, "name": name, "reason": reason, "changes": changes,
        "community": community, "account": account, "check": check,
    })


# ---------- PART 1: go through every community on the website ----------

matched_ids = []  # CRM accounts we found on the website

for community in communities:
    matches = [account for account in accounts if is_match(community, account)]

    # Not in the CRM at all: suggest creating it
    if len(matches) == 0:
        reason = "On the website, but no CRM account has this address or name in this city."
        suggest("new account", community["name"], reason,
                new_account(community, "Created from the Bellhaven website."), community)
        continue

    # Put the account with the most points first. That is the one we keep
    matches.sort(key=lambda account: points(community, account), reverse=True)
    keep = matches[0]
    for account in matches:
        matched_ids.append(account["account_id"])

    # If even the best copy has almost no clues, warn the reviewer
    weak = ""
    if len(matches) > 1 and points(community, keep) < 2:
        weak = "Weak evidence for which copy to keep."

    # The other copies are duplicates: suggest marking them Inactive
    for copy in matches[1:]:
        reason = ("Same place as " + keep["name"] + " (" + keep["account_id"] + "). Points: "
                  + str(points(community, keep)) + " for that one, "
                  + str(points(community, copy)) + " for this one.")
        suggest("duplicate", copy["name"], reason, {
            "duplicate_of_account": keep["account_id"],
            "status": "Inactive",
            "note": add_note(copy, "Duplicate of " + keep["account_id"] + "."),
        }, community, copy, weak)

    changes = {}
    reasons = []

    # CHECK 1: is it under the wrong parent?
    if keep["parent_id"] != bellhaven_id:
        old_parent = keep["parent_name"] or "none"
        if must_keep_parent(keep):
            reason = ("Parent now: " + old_parent + ". It has revenue and an unpaid balance, "
                      "so keep it as it is and link it to a new account.")
            suggest("change of ownership", keep["name"], reason,
                    new_account(community, "New owner. Old account: " + keep["account_id"] + "."),
                    community, keep)
            continue  # leave the old account alone, go to the next community
        changes["parent_id"] = bellhaven_id
        reasons.append("Old parent: " + old_parent + ". New parent: Bellhaven Senior Living.")

    # CHECK 2: is the name different from the website?
    if keep["name"] != community["name"]:
        changes["name"] = community["name"]
        reasons.append("Old name: " + keep["name"] + ". New name: " + community["name"] + ".")

    # CHECK 3: is the zip different from the website?
    if keep["billing_zip"] != community["zip"]:
        changes["billing_zip"] = community["zip"]
        reasons.append("Old zip: " + keep["billing_zip"] + ". New zip: " + community["zip"] + ".")

    # CHECK 4: is the street different? "Rd" and "Road" count as the same, so those are skipped
    if clean_street(keep["billing_street"]) != clean_street(community["street"]):
        changes["billing_street"] = community["street"]
        reasons.append("Old street: " + keep["billing_street"] + ". New street: " + community["street"] + ".")

    # CHECK 5: is the care type different? Some communities offer two, and either one is fine
    website_care = [care_words[care] for care in community["care"].split(" | ")]
    if keep["care_type"] not in website_care:
        changes["care_type"] = website_care[0]
        reasons.append("Old care type: " + keep["care_type"] + ". New care type: " + website_care[0] + ".")

    # The note to save in the CRM, made from the five checks above
    changes["note"] = add_note(keep, " ".join(reasons))

    # CHECK 6: is the phone different? It could be a direct line, so it is optional
    # on the review page, and phone-only differences have their own filter
    fix_type = "update" if reasons else "phone only"
    if keep["phone"] != community["phone"]:
        changes["phone"] = community["phone"]

    # Say why we think it is the same place
    if clean_street(keep["billing_street"]) == clean_street(community["street"]):
        reason = "Same address as the website: " + community["street"] + ", " + community["city"] + "."
    else:
        reason = "Same name and city as the website, but a different street."
    if keep["billing_street"].startswith("PO Box"):
        weak = "The PO box may be where its bills go."

    # Only suggest a fix if something is different (the note alone does not count)
    if len(changes) > 1:
        suggest(fix_type, keep["name"], reason, changes, community, keep, weak)


# ---------- PART 2: Bellhaven accounts that are not on the website ----------

for account in accounts:
    # Skip other companies' accounts, ones we matched, and ones already flagged
    if (account["parent_id"] != bellhaven_id or account["account_id"] in matched_ids
            or account["status"] != "Active"):
        continue

    # Is there an account at the same address under a different company?
    new_owner = None
    for other in accounts:
        if (other["parent_id"] and other["parent_id"] != bellhaven_id
                and other["billing_city"] == account["billing_city"]
                and other["billing_state"] == account["billing_state"]
                and clean_street(other["billing_street"]) == clean_street(account["billing_street"])):
            new_owner = other

    if new_owner and must_keep_parent(account):
        # Sold, and it owes money: keep it as it is, only link it to the new owner's account
        reason = ("Not on the website. Same address as " + new_owner["name"] + ", under "
                  + new_owner["parent_name"] + ". It has revenue and an unpaid balance, "
                  "so only link it to that account.")
        suggest("sold", account["name"], reason,
                {"chow_current_account": new_owner["account_id"]}, account=account)
    else:
        # We don't know what happened, so ask a person to check
        reason = "Under Bellhaven in the CRM, but not on the website. It may be sold or closed."
        suggest("needs review", account["name"], reason, {
            "status": "Needs Review",
            "note": add_note(account, "Not on the Bellhaven website. Check if it was sold or closed."),
        }, account=account)


# ---------- PART 3: show the list and save it for the review page ----------

for fix in fixes:
    print("\n" + fix["type"].upper(), "-", fix["name"])
    print("  ", fix["reason"])

print("\nTOTALS")
for fix_type in ["update", "new account", "duplicate", "change of ownership", "sold", "needs review", "phone only"]:
    print("  ", fix_type + ":", len([fix for fix in fixes if fix["type"] == fix_type]))
print("   all fixes:", len(fixes))

with open("fixes.json", "w") as file:
    json.dump(fixes, file, indent=2)
print("Saved to fixes.json")
