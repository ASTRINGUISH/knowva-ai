"""Generate the FICTIONAL KNOWVA AI demo dataset in ./sample_data.

All content describes "Orbitra Technologies", an invented company. Any resemblance to a real
organisation is coincidental. Usage:  python scripts/generate_sample_data.py
"""
import json
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
import pandas as pd
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'sample_data'
NOTICE = 'FICTIONAL SAMPLE DATA for the KNOWVA AI demo. Orbitra Technologies is an invented company.'


def handbook_pdf():
    pages = [
        ('Orbitra Technologies Employee Handbook (2025 Edition)',
         f'{NOTICE}\n\n1. Welcome\nWelcome to Orbitra Technologies. This handbook explains how we work, the leave you are '
         'entitled to, and the benefits available to every full-time employee.\n\n2. Working Hours\nThe standard working '
         'week is 40 hours, Monday to Friday. Core collaboration hours are 10:00 to 16:00 IST; outside core hours, '
         'employees may choose flexible start and finish times with their manager\'s agreement. Overtime must be '
         'pre-approved by the reporting manager.'),
        ('3. Leave Policy',
         '3.1 Annual leave: Every full-time employee receives 24 days of paid annual leave per calendar year. Leave '
         'accrues at 2 days per month of service.\n3.2 Carry forward: A maximum of 10 unused annual leave days may be '
         'carried forward into the next calendar year. Any balance above 10 days lapses on 31 March.\n3.3 Sick leave: '
         'Employees receive 12 days of paid sick leave per year. A medical certificate is required for sick leave '
         'longer than 3 consecutive days.\n3.4 Parental leave: The primary caregiver is entitled to 26 weeks of paid '
         'parental leave. The secondary caregiver is entitled to 4 weeks of paid parental leave.\n3.5 Requesting leave: '
         'Planned leave must be requested in the PeopleHub portal at least 5 working days in advance.'),
        ('4. Hybrid Work and Employment Terms',
         '4.1 Hybrid work: Orbitra follows a hybrid model. Employees work from the office at least 3 days per week, '
         'with Tuesday to Thursday as anchor days, and may work remotely for up to 2 days per week.\n4.2 Home office '
         'allowance: New employees receive a one-time home office allowance of INR 15,000.\n4.3 Probation: The '
         'probation period for new employees is 6 months.\n4.4 Notice period: After confirmation, the notice period is '
         '60 days for all employees.'),
        ('5. Benefits',
         '5.1 Health insurance: Employees are covered by a family floater health insurance policy with a sum insured of '
         'INR 5,00,000 per year, covering the employee, spouse and up to two children.\n5.2 Learning budget: Each '
         'employee has an annual learning and certification budget of INR 40,000.\n5.3 Employee referral bonus: A '
         'referral bonus of INR 50,000 is paid when the referred candidate completes 90 days of employment.\n5.4 '
         'Wellness: Employees may claim up to INR 1,000 per month for gym or wellness memberships.'),
    ]
    doc = fitz.open()
    for title, body in pages:
        page = doc.new_page(width=595, height=842)
        page.insert_text((50, 70), title, fontsize=15, fontname='helv')
        page.insert_textbox(fitz.Rect(50, 95, 545, 800), body, fontsize=11, fontname='helv', lineheight=1.4)
        page.insert_text((50, 820), f'Orbitra Technologies — Employee Handbook — page {doc.page_count}', fontsize=8)
    doc.save(OUT / 'Employee_Handbook.pdf')


def policies_docx():
    d = Document()
    d.add_heading('Orbitra Technologies — Company Policies', 0)
    d.add_paragraph(NOTICE)
    d.add_heading('Information Security Policy', level=1)
    d.add_paragraph('All passwords must be at least 14 characters long and must be changed every 180 days. '
                    'Multi-factor authentication (MFA) is mandatory for email, VPN and all production systems.')
    d.add_paragraph('Security incidents, including lost laptops and suspected phishing, must be reported to the '
                    'Security Operations team at security@orbitra.example within 2 hours of discovery.')
    d.add_paragraph('All company laptops must use full-disk encryption with BitLocker. Customer data must never be '
                    'stored on personal devices or personal cloud storage.')
    d.add_heading('Travel and Expense Policy', level=1)
    d.add_paragraph('Hotel stays for domestic travel are capped at INR 6,000 per night. International hotel stays are '
                    'capped at USD 180 per night. Economy class is used for flights shorter than 6 hours.')
    d.add_paragraph('Expense claims must be submitted in the FinDesk tool within 30 days of the expense date with '
                    'itemised receipts.')
    d.add_paragraph('Daily meal allowances by travel type are listed below.')
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = 'Travel type', 'Daily meal allowance'
    for a, b in [('Domestic', 'INR 1,200'), ('International', 'USD 60')]:
        r = t.add_row().cells
        r[0].text, r[1].text = a, b
    d.add_heading('Spending Approval Limits', level=1)
    d.add_paragraph('Purchase requests must be approved according to the following delegation of authority.')
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = 'Approver', 'Approval limit'
    for a, b in [('Manager', 'up to INR 50,000'), ('Director', 'up to INR 5,00,000'),
                 ('Chief Financial Officer', 'above INR 5,00,000')]:
        r = t.add_row().cells
        r[0].text, r[1].text = a, b
    d.add_heading('Code of Conduct', level=1)
    d.add_paragraph('Gifts or hospitality with a value above INR 3,000 must be declared to the Compliance team within '
                    '7 days. Concerns about unethical behaviour can be raised anonymously through the Orbitra Ethics '
                    'Line.')
    d.save(OUT / 'Company_Policies.docx')


TECH_MD = f"""# Nimbus Platform — Technical Documentation

> {NOTICE}

## Overview
Nimbus is Orbitra's multi-tenant analytics platform. It is composed of the Ingest service, the Query service and the
Portal web application. All services run on Kubernetes and store relational data in PostgreSQL 16.

## Authentication
Clients authenticate with the OAuth 2.0 client-credentials flow. Access tokens expire after 3600 seconds (one hour)
and must be refreshed by requesting a new token. API keys are scoped per tenant.

## Rate Limits
The public REST API allows 600 requests per minute per API key. Requests above the limit receive HTTP 429 with the
error code NIM-429 and a Retry-After header.

## Deployment
Nimbus uses blue-green deployments. A release is promoted only after automated smoke tests pass on the green
environment. Rollback is performed by switching traffic back to the blue environment.

## Reliability Targets
The platform targets 99.9% monthly availability. The recovery point objective (RPO) is 15 minutes and the
recovery time objective (RTO) is 4 hours. Database backups are taken every 15 minutes and retained for 35 days.

## Incident Management
Priority 1 (P1) incidents require an on-call engineer response within 15 minutes. P2 incidents require a response
within 1 hour. All P1 incidents need a written post-incident review within 5 working days.
"""

HELPDESK_TXT = f"""Orbitra IT Helpdesk — Frequently Asked Questions
{NOTICE}

How do I contact the IT helpdesk?
Call internal extension 4357 (HELP) or raise a ticket in the ServiceDesk portal. The helpdesk is staffed from
8:00 AM to 8:00 PM IST, Monday to Saturday.

How do I connect to the company network from home?
Use the OrbitConnect VPN client. OrbitConnect requires multi-factor authentication every 12 hours.

How long does it take to get a replacement laptop?
Standard laptop replacements are delivered within 3 working days of approval.
"""


def sales_csv():
    rows = []
    rev = {'North': [118, 124, 131, 142], 'South': [135, 141, 150, 163], 'East': [92, 97, 101, 110],
           'West': [126, 133, 129, 148]}
    for region, vals in rev.items():
        for q, v in zip(['Q1', 'Q2', 'Q3', 'Q4'], vals):
            rows.append({'Region': region, 'Quarter': f'{q} 2025', 'Product': 'Nimbus Analytics',
                         'Revenue_INR_Lakh': v, 'Units_Sold': v * 3, 'Target_Achievement_pct': round(v / 1.3, 1)})
    pd.DataFrame(rows).to_csv(OUT / 'Quarterly_Sales_2025.csv', index=False)


def performance_xlsx():
    head = pd.DataFrame([
        ['Engineering', 'Bengaluru', 412, 11.2], ['Engineering', 'Pune', 188, 9.8], ['Sales', 'Mumbai', 96, 16.4],
        ['Sales', 'Delhi', 74, 18.1], ['Human Resources', 'Bengaluru', 22, 6.5], ['Finance', 'Mumbai', 35, 5.9],
        ['Customer Success', 'Pune', 128, 13.7]], columns=['Department', 'Location', 'Headcount', 'Attrition_pct'])
    budget = pd.DataFrame([
        ['Engineering', 48.5, 44.2], ['Sales', 21.0, 19.6], ['Human Resources', 3.2, 2.9], ['Finance', 4.1, 3.8],
        ['Customer Success', 9.4, 9.1]], columns=['Department', 'Budget_FY2025_INR_Cr', 'Spent_FY2025_INR_Cr'])
    with pd.ExcelWriter(OUT / 'Regional_Performance_FY2025.xlsx', engine='openpyxl') as w:
        head.to_excel(w, sheet_name='Headcount', index=False)
        budget.to_excel(w, sheet_name='Budget', index=False)


def catalog_json():
    data = {
        'notice': NOTICE,
        'catalog_version': '2025.2',
        'currency': 'USD',
        'products': [
            {'sku': 'NIM-STD', 'name': 'Nimbus Standard', 'monthly_price_usd': 99, 'max_users': 10,
             'support': 'Email, next business day'},
            {'sku': 'NIM-PRO', 'name': 'Nimbus Professional', 'monthly_price_usd': 249, 'max_users': 50,
             'support': 'Email and chat, 8 hours'},
            {'sku': 'NIM-ENT', 'name': 'Nimbus Enterprise', 'monthly_price_usd': 499, 'max_users': 500,
             'support': '24x7 phone, 1 hour'},
        ],
    }
    (OUT / 'Product_Catalog.json').write_text(json.dumps(data, indent=2), encoding='utf-8')


def main():
    OUT.mkdir(exist_ok=True)
    handbook_pdf()
    policies_docx()
    (OUT / 'Nimbus_Technical_Documentation.md').write_text(TECH_MD, encoding='utf-8')
    (OUT / 'IT_Helpdesk_FAQ.txt').write_text(HELPDESK_TXT, encoding='utf-8')
    sales_csv()
    performance_xlsx()
    catalog_json()
    (OUT / 'README.md').write_text(
        '# Sample data (FICTIONAL)\n\n' + NOTICE + '\n\nGenerated by `scripts/generate_sample_data.py`. Load into the app '
        'with the **Load sample documents** button on the Knowledge Base page or `POST /api/demo/load-samples`.\n',
        encoding='utf-8')
    for p in sorted(OUT.iterdir()):
        print(f'{p.name:45s} {p.stat().st_size:>8,d} bytes')


if __name__ == '__main__':
    main()
