import base64
import io
import json
from types import SimpleNamespace
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from mailcheck import account_profiles as profiles, db, pilot_extract as extract
from mailcheck.web import pilot


def pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(612,792)
    font = DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),
                             NameObject('/BaseFont'):NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
    stream = DecodedStreamObject()
    stream.set_data(b'BT /F1 12 Tf 50 740 Td (Alex Example) Tj 0 -20 Td (alex@example.org) Tj 0 -20 Td (512-555-0123) Tj ET')
    page[NameObject('/Contents')] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_extract_and_reuse(tmp_path, monkeypatch):
    monkeypatch.setattr(db.config,"db_path",lambda:tmp_path/"pilot.sqlite")
    data = base64.b64encode(pdf()).decode()
    with db.session() as c:
        c.execute("INSERT INTO accounts(id,label,email,created_at) VALUES(1,'Test','alex@example.org','v1')")
        profiles.save_profile(c,1,profiles.ProfileText(text="123 Example St, Austin, TX 78701\nCompensation 170 - 230\nno need of Sponsorship\nopen to relocate\nstart immediately"))
        profiles.save_resume(c,1,profiles.ResumeUpload(filename="test.pdf",content_type="application/pdf",data=data))
    app = FastAPI()
    pilot.install(app)
    client = TestClient(app)
    path = "/api/pilot/profiles/1"
    body = {"email":"alex@example.org","revision":""}
    assert client.post(path+"/suggest",json=body).status_code == 403
    client.headers["x-offerpath-auto-bid-operator"]="admin:1"
    monkeypatch.setattr(extract.config,"load",lambda:SimpleNamespace(llm=SimpleNamespace(
        base_url="http://127.0.0.1:9999",model="test",use_json_mode=True)))
    def complete(self,system,user,**options):
        assert "Alex Example" in user and "Compensation" in user
        return json.dumps({"name":{"value":"Alex Example","quote":"Alex Example"},
                           "notice":{"value":"1 week","quote":"start immediately"},
                           "github":{"value":"github.com/fiction","quote":"not in resume"},
                           "sponsor":{"value":"Yes","quote":"no need of Sponsorship"}})
    monkeypatch.setattr(extract.LLMClient,"complete",complete)
    draft = client.post(path+"/suggest",json=body).json()
    assert draft["reusable"] and draft["model"] and draft["warnings"]
    assert draft["values"] == dict(name="Alex Example",phone="512-555-0123",address="123 Example St, Austin, TX 78701",
                                   salary="170000-230000",sponsor="No",relocation="Yes")
    assert client.get(path).status_code == 404
    save = dict(**body,source=draft["source"],useAccountResume=True,defaultsVersion="",
                fields=dict(name="Alex Example",same=True,address=draft["values"]["address"]),overrides={})
    assert client.post(path,json=save).is_success
    assert client.get(path).json()["pdf"] == data
    save["revision"]=client.get(path).json()["revision"]
    with db.session() as c:
        profiles.remove_resume(c,1)
    assert client.post(path,json=save).status_code==409


def test_conflict_and_mismatch(monkeypatch):
    monkeypatch.setattr(extract,"local_model",lambda *_: {})
    result=extract.suggest("Phone 212-555-0189",pdf(),"alex@example.org")
    assert "phone" not in result["values"]
    assert any("Conflicting" in warning for warning in result["warnings"])
    assert extract.suggest("",pdf(),"other@example.org")["mismatch"]


def test_docx_and_no_external_model(monkeypatch):
    monkeypatch.setattr(extract.config,"load",lambda:SimpleNamespace(llm=SimpleNamespace(
        base_url="https://public.example.org",model="test")))
    assert extract.local_model("private","private")=={}
    buf=io.BytesIO()
    with ZipFile(buf,"w") as doc:
        doc.writestr("word/document.xml","<doc><p><r><t>Name: Alex Example</t></r></p></doc>")
    assert extract.suggest("",buf.getvalue(),"alex@example.org")["values"]["name"]=="Alex Example"
    assert extract.suggest("Name: Alex Example",b"broken","alex@example.org")["values"]["name"]=="Alex Example"
