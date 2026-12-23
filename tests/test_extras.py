"""Results dates, F&O and surveillance read from NSE's public files."""
from scanner import extras as x

BM = """COMPANY NAME    SYMBOL     : BM DATE    : BM PURPOSE
HDFC Bank Limited HDFCBANK : 16-JAN-2027 : Financial Results To consider and approve the unaudited financial results for the quarter and nine months ended December 31, 2026
Rail Vikas Nigam Limited RVNL : 24-DEC-2026 : Dividend To consider, approve and declare Interim Dividend for FY 2026-27
M&M Limited M&M : 30-JAN-2027 : Financial Results/Dividend To consider financial results and dividend
2. To fix date and time of the meeting for results
"""
AN = """COMPANY NAME    SYMBOL    : ANNOUNCEMENTS
Sigma Limited SIGMAADV : Outcome of Board Meeting SIGMAADV : Sigma Limited has submitted to the Exchange, the financial results for the period ended September 30, 2026
Sigma Limited SIGMAADV : Clarification - Financial Results SIGMAADV : The Exchange has sought clarification for the quarter ended 30-Sep-2026
Other Limited OTHER : Shareholders meeting OTHER : Other Limited has informed the Exchange regarding voting results
"""


def test_reads_meetings_and_filed_results():
    meets, filed = x.read_day(BM, AN, "2026-12-22")
    assert meets == [("HDFCBANK", "2027-01-16", "2026-12"), ("M&M", "2027-01-30", "2026-12")]
    assert filed == [("SIGMAADV", "2026-09")]


def test_period_from_text_or_from_the_day():
    assert x.period_of("for the quarter ended 30-Sep-2026", "2026-11-09") == "2026-09"
    assert x.period_of("financial results of the Company for the period ended September 2026", "2026-11-09") == "2026-09"
    assert x.period_of("to approve results", "2027-02-10") == "2026-12"
    assert x.period_of("for the year ended March 31, 2019", "2026-05-10") == "2026-03"     # a stray old year is not believed


def test_last_and_next_results_day():
    m = [["2026-11-06", "2026-09", "2026-11-03"], ["2027-01-20", "2026-12", "2026-12-20"]]
    assert x.results_of(m, {"2026-09": "2026-11-09"}, "2026-12-22") == {"l": "2026-11-06", "lp": "2026-09", "n": "2027-01-20", "np": "2026-12"}
    assert x.results_of([], {"2026-09": "2026-11-09"}, "2026-12-22") == {"l": "2026-11-09", "lp": "2026-09"}      # no meeting notice: the filing day
    assert x.results_of([], {}, "2026-12-22") is None


def test_moved_meeting_uses_the_newest_notice():
    m = [["2027-01-20", "2026-12", "2026-12-20"], ["2027-01-15", "2026-12", "2027-01-05"]]
    assert x.results_of(m, {}, "2027-01-06")["n"] == "2027-01-15"
    m = [["2026-11-10", "2026-09", "2026-11-01"], ["2026-11-14", "2026-09", "2026-11-10"]]         # put off on the day itself
    r = x.results_of(m, {}, "2026-11-12")
    assert r == {"n": "2026-11-14", "np": "2026-09"}


def test_results_day_itself_still_counts_as_due():
    assert x.results_of([["2026-12-22", "2026-09", "2026-12-15"]], {}, "2026-12-22") == {"n": "2026-12-22", "np": "2026-09"}


def test_fo_list_leaves_out_the_indices():
    t = "UNDERLYING ,SYMBOL ,DEC-26\nNIFTY 50 ,NIFTY ,65\nDerivatives on Individual Securities,Symbol ,DEC-26\nABB INDIA ,ABB  ,125\nM & M ,M&M ,200\n"
    assert x.parse_fo(t) == ["ABB", "M&M"]


def test_surveillance_100_means_none():
    head = "ScripCode,Symbol,Series,GSM,Long_Term_Additional_Surveillance_Measure (Long Term ASM),Unsolicited_SMS,Insolvency_Resolution_Process(IRP),Short_Term_Additional_Surveillance_Measure (Short Term ASM),Pledge,Total Pledge,ESM\n"
    t = head + "NA,AAA,EQ,100,100,100,100,100,100,100,100\nNA,BBB,EQ,0,4,100,1,100,1,100,100\nNA,CCC,SM,100,100,100,100,1,100,100,2\n"
    assert x.parse_surveillance(t) == {"BBB": ["GSM 0", "ASM long-term 4", "Insolvency", "High pledge"], "CCC": ["ASM short-term 1", "ESM 2"]}


def test_newest_filing_that_matters_per_category():
    base = {"sym": "AAA", "matter": 1, "kind": "ann", "url": "u"}
    items = [{**base, "t": "2026-12-22T10:00", "cat": "Order wins", "subj": "New order"}, {**base, "t": "2026-12-20T10:00", "cat": "Order wins", "subj": "Old order"},
             {**base, "t": "2026-12-21T10:00", "cat": "Deals", "subj": "JV"}, {**base, "t": "2026-12-22T11:00", "cat": "Others", "subj": "x"},
             {**base, "t": "2026-12-22T11:00", "cat": "Deals", "matter": 0, "subj": "y"}]
    assert [a[2] for a in x.latest_filings(items, {"AAA"})["AAA"]] == ["New order", "JV"]
