from expense.ocr import read_bill, find_gst, find_amount, find_date

print(find_date("Date 28-11-2026"))              # 2026-11-28
print(find_date("Bill Date: 05/12/2026"))        # 2026-12-05
print(find_date("Check-in: 26-11-2026"))         # None
print(find_date("Date 31-02-2026"))              # None
print(find_date("no date here"))                 # None
print(find_date("Date: 05.12.2026"))             # 2026-12-05
print(find_date("DATE : 5-12-2026"))             # 2026-12-05

text = read_bill("sample_bill.jpg")
print(find_date(text))                           # 2026-11-28