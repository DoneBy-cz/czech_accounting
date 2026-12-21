# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Synthetic camt.053 statements for tests.

Element order and names (CdtDbtInd, Sts/Cd, Pty/Nm, ValDt/DtTm) come from the ISO schemas
camt.053.001.02 and camt.053.001.08, not from the importer.
"""
IBAN = "CZ6508000000192000145399"

CAMT_02 = ('<?xml version="1.0" encoding="UTF-8"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt>'
        '<GrpHdr><MsgId>M-1</MsgId><CreDtTm>2026-10-21T08:00:00</CreDtTm></GrpHdr><Stmt><Id>S-1</Id><CreDtTm>2026-10-21T08:00:00</CreDtTm>'
        '<Acct><Id><IBAN>CZ6508000000192000145399</IBAN></Id><Ccy>CZK</Ccy></Acct>'
        '<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="CZK">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-10-19</Dt></Dt></Bal>'
        '<Ntry><Amt Ccy="CZK">826.45</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>2026-10-20</Dt></BookgDt>'
        '<ValDt><Dt>2026-10-24</Dt></ValDt><AcctSvcrRef>C-1</AcctSvcrRef><BkTxCd><Prtry><Cd>NTRF</Cd></Prtry></BkTxCd>'
        '<NtryDtls><TxDtls><RmtInf><Strd><CdtrRefInf><Ref>0042</Ref></CdtrRefInf></Strd></RmtInf></TxDtls></NtryDtls></Ntry>'
        '<Ntry><Amt Ccy="CZK">100.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>2026-10-21</Dt></BookgDt>'
        '<ValDt><Dt>2026-10-21</Dt></ValDt><AcctSvcrRef>D-1</AcctSvcrRef><BkTxCd><Prtry><Cd>NTRF</Cd></Prtry></BkTxCd>'
        '<NtryDtls><TxDtls><RltdPties><Cdtr><Nm>Dodavatel</Nm></Cdtr></RltdPties><RmtInf><Ustrd>Poplatek</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>'
        '</Stmt></BkToCstmrStmt></Document>').encode()

# camt.053.001.08: status as Sts/Cd, counterparty name in Pty/Nm, date only as ValDt/DtTm (BookgDt is optional).
CAMT_08 = ('<?xml version="1.0" encoding="UTF-8"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"><BkToCstmrStmt>'
           '<GrpHdr><MsgId>M-8</MsgId><CreDtTm>2026-10-21T08:00:00</CreDtTm></GrpHdr><Stmt><Id>S-8</Id><CreDtTm>2026-10-21T08:00:00</CreDtTm>'
           '<Acct><Id><IBAN>CZ6508000000192000145399</IBAN></Id><Ccy>CZK</Ccy></Acct>'
           '<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="CZK">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-10-19</Dt></Dt></Bal>'
           '<Ntry><Amt Ccy="CZK">826.45</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts><Cd>BOOK</Cd></Sts><BookgDt><Dt>2026-10-20</Dt></BookgDt>'
           '<ValDt><Dt>2026-10-23</Dt></ValDt><AcctSvcrRef>E-1</AcctSvcrRef><BkTxCd><Prtry><Cd>NTRF</Cd></Prtry></BkTxCd>'
           '<NtryDtls><TxDtls><RltdPties><Dbtr><Pty><Nm>Odběratel</Nm></Pty></Dbtr></RltdPties>'
           '<RmtInf><Strd><CdtrRefInf><Ref>0042</Ref></CdtrRefInf></Strd></RmtInf></TxDtls></NtryDtls></Ntry>'
           '<Ntry><Amt Ccy="CZK">100.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts><Cd>BOOK</Cd></Sts>'
           '<ValDt><DtTm>2026-10-22T10:30:00+02:00</DtTm></ValDt><AcctSvcrRef>E-2</AcctSvcrRef><BkTxCd><Prtry><Cd>NTRF</Cd></Prtry></BkTxCd>'
           '<NtryDtls><TxDtls><RltdPties><Cdtr><Pty><Nm>Dodavatel</Nm></Pty></Cdtr></RltdPties><RmtInf><Ustrd>Poplatek</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>'
           '</Stmt></BkToCstmrStmt></Document>').encode()
