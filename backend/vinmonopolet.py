import argparse
import json
import os
from pathlib import Path
import time
import webbrowser

from bs4 import BeautifulSoup
import dotenv
import pandas as pd
import questionary
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import juleol

dotenv.load_dotenv(".env")

api_url = "https://apis.vinmonopolet.no/products/v0/details-normal"
norm_url = "https://www.vinmonopolet.no/p/{pid}"
api_key = os.environ["VINMONOPOLET_KEY"]
retry_strategy = Retry(
    total=5,
    backoff_factor=2,
    status_forcelist=[429, 500, 502, 503, 504],
    respect_retry_after_header=True,
)
s = requests.Session()
s.mount("http://", HTTPAdapter(max_retries=retry_strategy))
s.mount("https://", HTTPAdapter(max_retries=retry_strategy))

s.headers["Cache-Control"] = "no-cache"
s.headers["Ocp-Apim-Subscription-Key"] = api_key
s.headers.update(
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    }
)


def get_product_id(name: str):
    r = s.get(
        api_url,
        params={"productShortNameContains": name.replace(" ", "_")},
        timeout=5,
    )
    r.raise_for_status()
    j = json.loads(r.text)
    return [d["basic"]["productId"] for d in j]


def scrape_info(pid: str):
    r = s.get(f"https://www.vinmonopolet.no/p/{pid}")
    try:
        r.raise_for_status()
    except requests.HTTPError as ex:
        print(ex)
        return {}
    soup = BeautifulSoup(r.content, features="html.parser")

    info = {}
    for li in soup.find_all("li", {"class": "uAKhCNWo"}):
        label = "aria-label"
        if li.has_attr(label):
            char, value = li[label].split(",")
            char = char.strip().lower()
            num, den = value.strip().split("av")
            pct = float(num.strip()) / float(den.strip())

            info[char] = pct
    info["land"] = (
        soup.find("li", {"data-track-link-click": "product-land-distrikt"})
        .find_all("span")[1]
        .get_text()
    )
    info["produsent"] = (
        soup.find("li", {"data-track-link-click": "product-produsent"})
        .find_all("span")[1]
        .get_text()
    )
    for li in soup.find_all("li"):
        for span in li.find_all("span"):
            if span.get_text() == "Metode":
                info["metode"] = li.find_all("span")[1].get_text()
                break
    return info


parser = argparse.ArgumentParser()
parser.add_argument("-i", "--interactive", action="store_true")
args = parser.parse_args()

csv = Path("pids.csv")

if csv.exists():
    pids = pd.read_csv(csv)
else:
    pids = juleol.get_data("Statistikk Juleøl.xlsx")
    pids["productIds"] = pids["Navn"].apply(get_product_id)
    pids.to_csv(csv, index=False)

df = pids.copy()
df["productIds"] = df["productIds"].apply(eval)
has_one_id = df["productIds"].map(len) == 1

df.loc[has_one_id, "productId"] = df.loc[has_one_id, "productIds"].str[0]

has_multiple_ids = df["productIds"].map(len) > 1
df.loc[has_multiple_ids, "links"] = [
    [norm_url.format(pid=pid) for pid in pid_list]
    for pid_list in df.loc[has_multiple_ids, "productIds"]
]

df = df[df["productIds"].map(len) != 1]
df = df.drop(
    columns=[
        "Score Espen",
        "Score Bjønna",
        "Score Hallvard",
        "Score Kristaver",
        "Score Total",
    ]
)


to_fill = Path("to_fill.csv")

# Should maybe move up
if to_fill.exists():
    tmp = pd.read_csv(to_fill)
    df = tmp[tmp["productIds"].map(len) != 1]
    df["productIds"] = df["productIds"].apply(eval)
    df["links"] = df["links"].apply(lambda x: eval(x) if pd.notna(x) else [])
    df["productId"] = df["productId"].astype("string")

if args.interactive:
    for i, row in df[
        (df["productIds"].map(len) > 1) & df["productId"].isna()
    ].iterrows():
        for link in row["links"]:
            webbrowser.open_new_tab(link)

        c = questionary.select(
            f"Select correct product ID for {row['Navn']} ({row['year']}) (ABV: {row['ABV']}, L: {row['Volum (L)']}, price: {row['Pris (kr)']})",
            row["productIds"],
        ).ask()
        if not c:
            break
        df.loc[i, "productId"] = c
        df.to_csv(to_fill, index=False)

    print(
        "The following entires have no matching product IDs, "
        "please provide manually."
    )
    for i, row in df[
        (df["productIds"].map(len) == 0)
        & df["productId"].isna()
        & (df["ABV"] >= 0.05)
    ].iterrows():
        while True:
            pid = input(
                f"Enter ID for {row['Navn']} ({row['year']}) (ABV: {row['ABV']}, L: {row['Volum (L)']}, price: {row['Pris (kr)']}): "
            )
            if not pid:
                break
            if pid.isdigit():
                df.loc[i, "productId"] = pid
                df.to_csv(to_fill, index=False)
                break
            print("ID must be a number")

print(pids.shape)
print(df.shape)

if False:
    results = dd["productIds"].apply(lambda x: scrape_info(x[0]))
    print(results)
    dd = dd.join(pd.DataFrame(results.tolist(), index=dd.index))
    dd.to_csv("enhanced.csv")
