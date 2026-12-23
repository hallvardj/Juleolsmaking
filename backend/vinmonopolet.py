import json
import os
from pathlib import Path
import webbrowser

from bs4 import BeautifulSoup
import dotenv
import pandas as pd
import questionary
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import juleol

PIDS_COLS = ["Navn", "productIds"]
FILL_COLS = [
    "Navn",
    "Bryggeri",
    "Type",
    "ABV",
    "Volum (L)",
    "Pris (kr)",
    "year",
    "productIds",
    "productId",
    "links",
]
STATE_COLS = ["Navn", "productIds", "productId", "links"]
ALL_COLS = [
    "Nummer",
    "Navn",
    "Bryggeri",
    "Type",
    "ABV",
    "Volum (L)",
    "Pris (kr)",
    "Score Espen",
    "Score Bjønna",
    "Score Hallvard",
    "Score Kristaver",
    "Score Total",
    "year",
]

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


def get_possible_pids(df: pd.DataFrame) -> pd.DataFrame:
    pids_csv = Path("pids.csv")
    if pids_csv.exists():
        # pids should only have columns Navn and pids
        pids = pd.read_csv(pids_csv)[PIDS_COLS]
        pids["productIds"] = pids["productIds"].apply(eval)
        # Add rows not in pids
        pids.add(df[~df["Navn"].isin(pids["Navn"])])
    else:
        pids = df[PIDS_COLS[:-1]].copy()
        pids["productIds"] = [[] for _ in range(len(pids))]

    pids = pids.drop_duplicates(subset=["Navn"])

    need_pids = pids["productIds"].map(len) == 0
    print(
        f"PIDS: Found {(~need_pids).sum()} cached items, {need_pids.sum()} remaining"
    )
    pids.loc[need_pids, "productIds"] = pids.loc[need_pids, "Navn"].apply(
        get_product_id
    )
    print(
        f"Unable to find productIds for {(pids['productIds'].map(len) == 0).sum()} items"
    )
    pids.to_csv(pids_csv, index=False)
    return pids


def fill_pids(stats: pd.DataFrame, pids: pd.DataFrame):
    COLS = ["Navn", "Bryggeri", "Type", "ABV", "Volum (L)", "Pris (kr)", "year"]

    pids_filled = Path("pids_filled.csv")

    df = pd.merge(stats[COLS], pids, how="outer", on="Navn")

    has_one_id = df["productIds"].map(len) == 1
    df.loc[has_one_id, "productId"] = df.loc[has_one_id, "productIds"].str[0]

    has_multiple_ids = df["productIds"].map(len) > 1
    df.loc[has_multiple_ids, "links"] = [
        [norm_url.format(pid=pid) for pid in pid_list]
        for pid_list in df.loc[has_multiple_ids, "productIds"]
    ]

    for i, row in df[
        (df["productIds"].map(len) > 1) & df["productId"].isna()
    ].iterrows():
        for link in row["links"]:
            webbrowser.open_new_tab(link)

        c = questionary.select(
            f"Select correct product ID for {row['Navn']} ({row['year']}) (ABV: {row['ABV']}, L: {row['Volum (L)']}, price: {row['Pris (kr)']})",
            row["productIds"] + [questionary.Choice(title="None")],
        ).ask()
        if c == "None":
            df.loc[i, "productId"] = pd.NA
        df.loc[i, "productId"] = c

    df = df.drop("links", axis=1)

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
                break
            print("ID must be a number")

    df = df.drop("productIds", axis=1)

    df.to_csv(pids_filled, index=False)
    return df


def get_info(df: pd.DataFrame):
    results = df["productIds"].apply(lambda x: scrape_info(x[0]))
    print(results)
    df = df.join(pd.DataFrame(results.tolist(), index=df.index))
    df.to_csv("enhanced.csv")


def main() -> None:
    stats = juleol.get_data("Statistikk Juleøl.xlsx")
    enriched_csv = Path("enriched.csv")

    pids = get_possible_pids(stats)
    pids = fill_pids(stats, pids)
    print(pids.to_string())


if __name__ == "__main__":
    main()
