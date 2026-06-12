#!/usr/bin/env python3
"""StockLens server — fetches Yahoo Finance data via yfinance. Cloud-ready."""

import json, math, os
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import yfinance as yf

PORT = int(os.environ.get('PORT', 5173))

def safe(val):
    try:
        v = float(val)
        if math.isnan(v) or math.isinf(v): return None
        return v
    except: return None

def pct(val):
    v = safe(val)
    return round(v * 100, 2) if v is not None else None

def extract_statement(df, row_defs):
    if df is None or df.empty:
        return {"headers": [], "rows": []}
    headers = [col.strftime('%Y') if hasattr(col, 'strftime') else str(col)[:4]
               for col in df.columns]
    rows = []
    for label, aliases in row_defs:
        matched = False
        for alias in aliases:
            if alias in df.index:
                values = [safe(v) for v in df.loc[alias]]
                rows.append({"label": label, "values": values})
                matched = True
                break
        if not matched:
            rows.append({"label": label, "values": [None] * len(headers)})
    return {"headers": headers, "rows": rows}

def build_payload(ticker_str, slim=False):
    t = yf.Ticker(ticker_str)
    info = t.info or {}

    inc = t.income_stmt
    bal = t.balance_sheet
    cf  = t.cashflow

    income_stmt = extract_statement(inc, [
        ("Revenue",          ["Total Revenue", "Revenue"]),
        ("Cost of Revenue",  ["Cost Of Revenue", "CostOfRevenue", "Cost of Revenue"]),
        ("Gross Profit",     ["Gross Profit", "GrossProfit"]),
        ("Operating Income", ["Operating Income", "EBIT", "Total Operating Income As Reported"]),
        ("EBITDA",           ["EBITDA", "Ebitda", "Normalized EBITDA", "Reconciled EBITDA"]),
        ("Pre-Tax Income",   ["Pretax Income", "Income Before Tax"]),
        ("Net Income",       ["Net Income", "Net Income Common Stockholders", "Net Income Including Noncontrolling Interests"]),
        ("Diluted EPS",      ["Diluted EPS", "Basic EPS"]),
    ])
    balance_sheet = extract_statement(bal, [
        ("Cash & Equivalents",   ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments", "Cash And Short Term Investments"]),
        ("Current Assets",       ["Current Assets", "Total Current Assets"]),
        ("Total Assets",         ["Total Assets"]),
        ("Current Liabilities",  ["Current Liabilities", "Total Current Liabilities"]),
        ("Long Term Debt",       ["Long Term Debt", "Long-Term Debt", "Long Term Debt And Capital Lease Obligation"]),
        ("Total Debt",           ["Total Debt"]),
        ("Total Liabilities",    ["Total Liabilities Net Minority Interest", "Total Liabilities", "Total Liab"]),
        ("Stockholders' Equity", ["Stockholders Equity", "Common Stock Equity", "Total Stockholder Equity"]),
    ])
    cash_flow = extract_statement(cf, [
        ("Operating Cash Flow", ["Operating Cash Flow", "Cash From Operations", "Total Cash From Operating Activities"]),
        ("Capital Expenditure", ["Capital Expenditure", "Capital Expenditures", "Purchase Of Property Plant And Equipment"]),
        ("Free Cash Flow",      ["Free Cash Flow"]),
        ("Stock-Based Comp",    ["Stock Based Compensation", "Share Based Compensation"]),
        ("Dividends Paid",      ["Common Stock Dividend Paid", "Dividends Paid", "Payment Of Dividends"]),
        ("Net Debt Issuance",   ["Net Issuance Payments Of Debt", "Net Debt Issuance", "Proceeds From Issuance Of Debt"]),
    ])

    def rev(idx):
        for row in income_stmt["rows"]:
            if row["label"] == "Revenue":
                vals = [v for v in row["values"] if v is not None]
                if idx < len(vals): return vals[idx]
        return None

    def fcf_val(idx):
        for row in cash_flow["rows"]:
            if row["label"] == "Free Cash Flow":
                vals = [v for v in row["values"] if v is not None]
                if idx < len(vals): return vals[idx]
        return None

    def stmt_val(stmt, label):
        for row in stmt["rows"]:
            if row["label"] == label:
                vals = [v for v in row["values"] if v is not None]
                return vals[0] if vals else None
        return None

    rev0, rev1, rev3 = rev(0), rev(1), rev(3)
    fcf0, fcf1 = fcf_val(0), fcf_val(1)

    revenue_growth = round((rev0 - rev1) / abs(rev1) * 100, 2) if rev0 and rev1 else None
    rev_cagr = round(((rev0/rev3)**(1/3) - 1)*100, 2) if rev0 and rev3 and rev3 > 0 else None
    fcf_growth = round((fcf0 - fcf1) / abs(fcf1) * 100, 2) if fcf0 and fcf1 else None
    fcf_margin = round(fcf0 / rev0 * 100, 2) if fcf0 and rev0 else None
    eps_growth = pct(info.get("earningsGrowth")) if info.get("earningsGrowth") else None

    # Buffett-Lynch fields
    market_cap   = safe(info.get("marketCap"))
    insider_pct  = pct(info.get("heldPercentInsiders"))
    inst_pct     = pct(info.get("heldPercentInstitutions"))

    op_inc   = stmt_val(income_stmt, "Operating Income")
    eq_val   = stmt_val(balance_sheet, "Stockholders' Equity")
    debt_val = stmt_val(balance_sheet, "Total Debt")
    cash_bs  = stmt_val(balance_sheet, "Cash & Equivalents")
    tax_rate = safe(info.get("effectiveTaxRate")) or 0.21
    roic = None
    if op_inc and eq_val:
        invested_capital = (eq_val or 0) + (debt_val or 0) - (cash_bs or 0)
        if invested_capital > 0:
            roic = round(op_inc * (1 - tax_rate) / invested_capital * 100, 2)

    fcf_yield = round(fcf0 / market_cap * 100, 2) if fcf0 and market_cap and market_cap > 0 else None

    payload = {
        "name":     info.get("longName") or info.get("shortName") or ticker_str,
        "sector":   info.get("sector", ""),
        "industry": info.get("industry", ""),
        "exchange": info.get("exchange", ""),
        "price":    safe(info.get("currentPrice") or info.get("regularMarketPrice")),
        "revenueGrowth":    revenue_growth,
        "epsGrowth":        eps_growth,
        "fcfGrowth":        fcf_growth,
        "revenueCagr":      rev_cagr,
        "fwdRevenueGrowth": pct(info.get("revenueGrowth")),
        "peg":              safe(info.get("pegRatio")),
        "pe":           safe(info.get("trailingPE")),
        "forwardPe":    safe(info.get("forwardPE")),
        "pb":           safe(info.get("priceToBook")),
        "evEbitda":     safe(info.get("enterpriseToEbitda")),
        "ps":           safe(info.get("priceToSalesTrailing12Months")),
        "pfcf":         safe(info.get("priceToFreeCashflows") or info.get("priceToFCF")),
        "divYield":     round(info["dividendYield"]*100, 2) if info.get("dividendYield") else None,
        "grossMargin":   pct(info.get("grossMargins")),
        "opMargin":      pct(info.get("operatingMargins")),
        "netMargin":     pct(info.get("profitMargins")),
        "roe":           pct(info.get("returnOnEquity")),
        "roa":           pct(info.get("returnOnAssets")),
        "debtEq":        safe(info.get("debtToEquity", 0)) / 100 if info.get("debtToEquity") else None,
        "currentRatio":  safe(info.get("currentRatio")),
        "fcfMargin":     fcf_margin,
        "sharesOutstanding": safe(info.get("sharesOutstanding")),
        "totalCash":         safe(info.get("totalCash") or info.get("cash")),
        "totalDebt":         safe(info.get("totalDebt")),
        # Buffett-Lynch
        "marketCap":         market_cap,
        "insiderOwnership":  insider_pct,
        "instOwnership":     inst_pct,
        "roic":              roic,
        "fcfYield":          fcf_yield,
    }
    if not slim:
        payload["income_stmt"]   = income_stmt
        payload["balance_sheet"] = balance_sheet
        payload["cash_flow"]     = cash_flow
    return payload

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args): pass

    def do_OPTIONS(self):
        self.send_response(200)
        self._cors()
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        if parsed.path == "/":
            body = b'{"status":"StockLens server is running"}'
            self.send_response(200); self._cors()
            self.send_header("Content-Type","application/json")
            self.end_headers(); self.wfile.write(body); return

        if parsed.path == "/quote":
            ticker = params.get("ticker", [None])[0]
            if not ticker:
                self.send_response(400); self._cors(); self.end_headers()
                self.wfile.write(b'{"error":"Missing ticker"}'); return
            try:
                print(f"[StockLens] Fetching {ticker.upper()} ...")
                data = build_payload(ticker.upper())
                body = json.dumps(data).encode()
                self.send_response(200); self._cors()
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",len(body))
                self.end_headers(); self.wfile.write(body)
                print(f"[StockLens] OK — {data.get('name')}")
            except Exception as e:
                err = json.dumps({"error": str(e)}).encode()
                self.send_response(500); self._cors()
                self.send_header("Content-Type","application/json")
                self.end_headers(); self.wfile.write(err)
                print(f"[StockLens] Error: {e}")
            return

        if parsed.path == "/screen":
            tickers_param = params.get("tickers", [None])[0]
            if not tickers_param:
                self.send_response(400); self._cors(); self.end_headers()
                self.wfile.write(b'{"error":"Missing tickers"}'); return
            tickers = [t.strip().upper() for t in tickers_param.split(",") if t.strip()][:15]
            results = []
            for ticker in tickers:
                try:
                    print(f"[StockLens] Screening {ticker} ...")
                    data = build_payload(ticker, slim=True)
                    data['ticker'] = ticker
                    results.append(data)
                except Exception as e:
                    results.append({'ticker': ticker, 'name': ticker, 'error': str(e)})
                    print(f"[StockLens] Screen error {ticker}: {e}")
            body = json.dumps(results).encode()
            self.send_response(200); self._cors()
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",len(body))
            self.end_headers(); self.wfile.write(body)
            return

        self.send_response(404); self._cors(); self.end_headers()
        self.wfile.write(b'{"error":"Not found"}')

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin","*")
        self.send_header("Access-Control-Allow-Methods","GET,OPTIONS")
        self.send_header("Access-Control-Allow-Headers","*")

if __name__ == "__main__":
    print(f"[StockLens] Server running on port {PORT}")
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
