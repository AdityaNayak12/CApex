"""Builders for synthetic PF and ESI inputs: a payroll register CSV, ECR 2.0 text, an ESIC contribution file and challan listings."""

from decimal import ROUND_HALF_UP, Decimal


def rupee(value):
    return int(Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def register_csv(rows):
    """rows: (employee_id, name, uan, month, gross, basic_da, employee_pf[, ip_number, employee_esi])."""
    header = "Employee Code,Employee Name,UAN,Month,Gross,Basic + DA,Employee PF"
    lines = [header + (",IP Number,Employee ESI" if rows and len(rows[0]) == 9 else "")]
    lines += [",".join(str(value) for value in row) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def ecr_text(members):
    """members: (uan, name, gross, epf_wages, ee_share); EPS on wages up to the ceiling, ER = ee - eps."""
    lines = []
    for uan, name, gross, epf_wages, ee, *rest in members:
        eps_wages = rest[0] if rest else epf_wages
        eps = rupee(Decimal(eps_wages) * Decimal("0.0833"))
        lines.append("#~#".join(str(v) for v in (uan, name, gross, epf_wages, eps_wages, epf_wages, ee, eps, ee - eps, 0, 0)))
    return ("\n".join(lines) + "\n").encode()


def challans_csv(rows):
    """rows: (wage_month, trrn, paid_on dd/mm/yyyy, employee_share, total[, ac1, ac2, ac10, ac21, ac22]); headers as on an EPFO challan."""
    accounts = ",A/C.01 (Rs.),A/C.02 (Rs.),A/C.10 (Rs.),A/C.21 (Rs.),A/C.22 (Rs.)" if rows and len(rows[0]) == 10 else ""
    lines = ["Wage Month,TRRN,Payment Date,Employee Share,Total" + accounts]
    lines += [",".join(str(value) for value in row) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def esi_return_csv(rows):
    """rows: (ip_number, name, days, wages, reason); headers as in the ESIC upload template."""
    lines = ["IP Number (10 Digits),IP Name( Only alphabets and space ),No of Days for which wages paid/payable during the month,"
             "Total Monthly Wages,Reason Code for Zero workings days(numeric only),Last Working Day( Format DD/MM/YYYY )"]
    lines += [",".join(str(value) for value in row) + "," for row in rows]
    return ("\n".join(lines) + "\n").encode()
