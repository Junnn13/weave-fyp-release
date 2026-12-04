"""Deterministic Office/PDF/email renderers. No URLs are fetched or code evaluated."""
from __future__ import annotations
from datetime import date,datetime,timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from io import BytesIO
import re
import textwrap
import base64
from xml.sax.saxutils import escape
from app.artifacts.content import ArtifactError, sections, email_content, plain

MAX_BYTES=5_000_000


def _available_width(section):
    return section.page_width-section.left_margin-section.right_margin


def _weights(headers,rows):
    values=[]
    for index,header in enumerate(headers):
        samples=[header]+[row[index] for row in rows[:40] if index<len(row)]
        longest=max((len(str(item)) for item in samples),default=8)
        average=sum(len(str(item)) for item in samples)/max(1,len(samples))
        values.append(max(12,min(64,0.55*longest+0.45*average)))
    total=sum(values) or 1
    return [value/total for value in values]


def _column_widths(headers,rows,available_inches):
    headers=[str(h) for h in headers]
    props=_weights(headers,rows)
    minimum=[]
    for header in headers:
        if re.search(r'\btype\b',header,re.I):minimum.append(.75)
        elif re.search(r'status',header,re.I):minimum.append(.65)
        elif re.search(r'action|recommend|notes?',header,re.I):minimum.append(.9)
        elif len(headers)>=5:minimum.append(.9)
        else:minimum.append(1.1)
    total_min=sum(minimum)
    if total_min>=available_inches:
        scale=available_inches/total_min
        return [value*scale for value in minimum]
    remaining=available_inches-total_min
    total_weight=sum(props) or 1
    return [minimum[index]+remaining*props[index]/total_weight for index in range(len(headers))]


def _set_cell_margins(table,top=40,bottom=40,left=60,right=60):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tblPr=table._tbl.tblPr
    margins=OxmlElement('w:tblCellMar')
    for name,value in (('top',top),('left',left),('bottom',bottom),('right',right)):
        node=OxmlElement('w:'+name);node.set(qn('w:w'),str(value));node.set(qn('w:type'),'dxa');margins.append(node)
    tblPr.append(margins)


def _set_table_layout(table,widths):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tblPr=table._tbl.tblPr
    layout=OxmlElement('w:tblLayout');layout.set(qn('w:type'),'fixed');tblPr.append(layout)
    table.autofit=False
    for row in table.rows:
        for index,cell in enumerate(row.cells):
            if index<len(widths):cell.width=widths[index]
    for index,column in enumerate(table.columns):
        if index<len(widths):column.width=widths[index]


def _repeat_header(row):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    trPr=row._tr.get_or_add_trPr();header=OxmlElement('w:tblHeader');header.set(qn('w:val'),'true');trPr.append(header)


def _shade(cell,fill):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tcPr=cell._tc.get_or_add_tcPr();shading=OxmlElement('w:shd');shading.set(qn('w:fill'),fill);tcPr.append(shading)


def _table(doc,block,section):
    from docx.shared import Inches,Pt
    from docx.enum.table import WD_TABLE_ALIGNMENT
    headers=list(block['headers']);rows=[list(row) for row in block['rows']]
    if len(headers)>5:
        # Content normalisation should already reduce this; keep a safe fallback.
        rows=[[row[0], '; '.join(value for value in row[1:-1] if value), row[-1]] for row in rows]
        headers=[headers[0],'Details',headers[-1]]
    table=doc.add_table(rows=1,cols=len(headers));table.style='Table Grid';table.alignment=WD_TABLE_ALIGNMENT.CENTER
    width=_available_width(section)/914400;widths=[Inches(value) for value in _column_widths(headers,rows,width)]
    _set_table_layout(table,widths);_set_cell_margins(table)
    for index,(cell,value) in enumerate(zip(table.rows[0].cells,headers)):
        cell.text=''
        paragraph=cell.paragraphs[0];run=paragraph.add_run(str(value));run.bold=True;run.font.size=Pt(9);run.font.name='Calibri'
        paragraph.paragraph_format.space_after=Pt(1);paragraph.paragraph_format.line_spacing=1.0
        _shade(cell,'E8E5F4')
    _repeat_header(table.rows[0])
    for row in rows:
        cells=table.add_row().cells
        for index,value in enumerate(row):
            cell=cells[index];cell.text=''
            paragraph=cell.paragraphs[0];run=paragraph.add_run(str(value));run.font.size=Pt(9);run.font.name='Calibri'
            paragraph.paragraph_format.space_after=Pt(1);paragraph.paragraph_format.line_spacing=1.0
            from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
            cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.TOP
    doc.add_paragraph().paragraph_format.space_after=Pt(1)


def _landscape(doc,target):
    from docx.enum.section import WD_ORIENT,WD_SECTION
    from docx.shared import Inches
    current=doc.sections[-1]
    is_landscape=current.page_width>current.page_height
    if is_landscape==target:return
    section=doc.add_section(WD_SECTION.NEW_PAGE)
    if target:
        section.orientation=WD_ORIENT.LANDSCAPE
        section.page_width,section.page_height=current.page_height,current.page_width
    else:
        section.orientation=WD_ORIENT.PORTRAIT
        section.page_width,section.page_height=Inches(8.27),Inches(11.69)
    section.top_margin=section.bottom_margin=Inches(.65);section.left_margin=section.right_margin=Inches(.65)


def render_docx(model):
    from docx import Document
    from docx.shared import Inches,Pt,RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    doc=Document();section=doc.sections[0]
    section.page_width=Inches(8.27);section.page_height=Inches(11.69)
    section.top_margin=section.bottom_margin=Inches(.75);section.left_margin=section.right_margin=Inches(.75)
    style=doc.styles['Normal'];style.font.name='Calibri';style.font.size=Pt(10.5);style.paragraph_format.space_after=Pt(5);style.paragraph_format.line_spacing=1.08
    for name,size in (('Heading 1',14),('Heading 2',11.5)):
        style=doc.styles[name];style.font.name='Calibri';style.font.size=Pt(size);style.font.color.rgb=RGBColor(0x34,0x30,0x4B);style.paragraph_format.keep_with_next=True;style.paragraph_format.space_before=Pt(12 if name=='Heading 1' else 8);style.paragraph_format.space_after=Pt(5)
    doc.core_properties.title=model['title'];doc.core_properties.author='Weave';doc.core_properties.subject='Generated working output; human review required'
    for current in doc.sections:current.header.paragraphs[0].text='WEAVE  |  Reviewable working output'
    doc.add_heading(model['title'],0);subtitle=doc.add_paragraph(model['notice'],style='Subtitle');subtitle.paragraph_format.space_after=Pt(10)
    for item in sections(model):
        wide=any(block.get('kind')=='table' and len(block.get('headers',[]))>5 for block in item['blocks'])
        _landscape(doc,wide)
        heading=doc.add_heading(item['title'],1);heading.paragraph_format.keep_with_next=True
        for block in item['blocks']:
            if block['kind']=='table':_table(doc,block,doc.sections[-1])
            elif block['kind']=='heading':doc.add_heading(block['text'],2)
            elif block['kind']=='bullet':
                paragraph=doc.add_paragraph(block['text'],style='List Bullet');paragraph.paragraph_format.space_after=Pt(3)
            else:doc.add_paragraph(block['text'])
    for current in doc.sections:
        footer=current.footer.paragraphs[0];footer.text='Weave • human review required  |  Page '
        field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE');footer._p.append(field)
    output=BytesIO();doc.save(output);return output.getvalue()


def cell_value(value):
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
        try:return date.fromisoformat(value)
        except ValueError:pass
    if re.fullmatch(r'-?(?:0|[1-9]\d{0,12})(?:\.\d{1,8})?',value):return float(value) if '.' in value else int(value)
    return value


def render_xlsx(model):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.workbook.properties import CalcProperties
    def check(value):
        if isinstance(value,str) and len(value)>32767:raise ArtifactError('content_limit')
        if isinstance(value,dict):
            for item in value.values():check(item)
        elif isinstance(value,list):
            for item in value:check(item)
    check(model)
    book=Workbook();overview=book.active;overview.title='Overview'
    book.properties.creator='Weave';book.properties.title=model['title'];book.properties.description='Reviewable task output, not approved advice'
    for row in [['Deliverable',model['title']],['Task',model['task_id']],['Reference',model['task_reference']],['Router',model['router_version']],['Review state',model['review_state']],['Evidence entries',len(model['evidence'])],['Notice',model['notice']]]:overview.append(row)
    content=book.create_sheet('Content');content.append(['Section','Content'])
    notes=book.create_sheet('Review and coverage');notes.append(['Category','Detail']);notes.append(['Review notice',model['notice']])
    for value in model['review_notes']:notes.append(['Material limitation',value])
    for value in model['coverage']:notes.append(['Coverage note',value])
    for value in model.get('technical',[]):notes.append(['Technical note',value])
    evidence=book.create_sheet('Evidence');evidence.append(['Source ID','Title / origin','Locator','Evidence / claim','Source address (not fetched)'])
    for item in model['evidence']:evidence.append([item['id'],item['title'],item['locator'],item['fact'],item['url']])
    tables=0
    for item in sections(model):
        for block in item['blocks']:
            if block['kind']=='table':
                tables+=1;sheet=book.create_sheet('Table '+str(tables));sheet.append(block['headers'])
                for row in block['rows']:sheet.append([cell_value(value) for value in row])
            else:content.append([item['title'],block['text']])
    for sheet in book:
        sheet.freeze_panes='A2';sheet.auto_filter.ref=sheet.dimensions
        for row in sheet:
            for cell in row:
                if isinstance(cell.value,str):
                    if len(cell.value)>32767:raise ArtifactError('content_limit')
                    cell.data_type='s';cell.quotePrefix=True;cell.hyperlink=None
                cell.alignment=Alignment(vertical='top',wrap_text=True)
                cell.font=Font(name='Calibri',size=11)
        for cell in sheet[1]:cell.fill=PatternFill('solid',fgColor='34304B');cell.font=Font(name='Calibri',bold=True,color='FFFFFF',size=11)
        for column in sheet.columns:
            letter=column[0].column_letter;sheet.column_dimensions[letter].width=24 if len(list(sheet.columns))>3 else 65
    if model['evidence']:overview['B6']="=COUNTA('Evidence'!A2:A"+str(len(model['evidence'])+1)+')'
    book.calculation=CalcProperties(fullCalcOnLoad=True)
    output=BytesIO();book.save(output);return output.getvalue()


def render_pptx(model):
    from pptx import Presentation
    from pptx.util import Inches,Pt
    from pptx.dml.color import RGBColor
    deck=Presentation();deck.slide_width=Inches(13.333);deck.slide_height=Inches(7.5)
    deck.core_properties.title=model['title'];deck.core_properties.author='Weave';deck.core_properties.subject='Reviewable working output'
    def slide(title,items,notes=''):
        if len(deck.slides)>=60:raise ArtifactError('content_limit')
        page=deck.slides.add_slide(deck.slide_layouts[6]);heading=page.shapes.add_textbox(Inches(.65),Inches(.35),Inches(12),Inches(1.1)).text_frame
        heading.text=title if len(title)<=150 else 'Continued content'
        for p in heading.paragraphs:p.font.size=Pt(28);p.font.bold=True;p.font.color.rgb=RGBColor.from_string('34304B')
        frame=page.shapes.add_textbox(Inches(.75),Inches(1.65),Inches(11.8),Inches(4.8)).text_frame;frame.word_wrap=True
        for i,value in enumerate(items):
            p=frame.paragraphs[0] if i==0 else frame.add_paragraph();p.text=value;p.font.size=Pt(20);p.space_after=Pt(14)
        footer=page.shapes.add_textbox(Inches(.7),Inches(7),Inches(12),Inches(.3)).text_frame;footer.text='WEAVE • human review required  |  '+str(len(deck.slides));footer.paragraphs[0].font.size=Pt(10)
        page.notes_slide.notes_text_frame.text=notes or '\n\n'.join(items)
        return page
    slide(model['title'],[model['notice']],model['title']+'\n'+model['notice'])
    for section in sections(model,technical=False):
        pending=[]
        def flush():
            if pending:slide(section['title'],pending[:]);pending.clear()
        for block in section['blocks']:
            if block['kind']=='table':
                flush()
                if len(block['headers'])>5 or any(len(value)>80 for row in [block['headers']]+block['rows'] for value in row):raise ArtifactError('content_limit')
                for index in range(0,len(block['rows']),6):
                    rows=block['rows'][index:index+6];page=slide(section['title'],[],plain(block))
                    table=page.shapes.add_table(len(rows)+1,len(block['headers']),Inches(.7),Inches(1.6),Inches(12),Inches(4.8)).table
                    for i,row in enumerate([block['headers']]+rows):
                        for j,value in enumerate(row):
                            cell=table.cell(i,j);cell.text=value
                            for p in cell.text_frame.paragraphs:p.font.size=Pt(12);p.font.bold=i==0
            else:
                for piece in textwrap.wrap(block['text'],width=220,break_long_words=True,replace_whitespace=False) or ['']:
                    if len(pending)==4:flush()
                    pending.append(piece)
        flush()
    output=BytesIO();deck.save(output);return output.getvalue()


def render_pdf(model):
    from pathlib import Path
    from reportlab.platypus import BaseDocTemplate,PageTemplate,Frame,Paragraph,Spacer,LongTable,TableStyle,NextPageTemplate,PageBreak
    from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
    from reportlab.lib import colors
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    regular=Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf');bold=regular.with_name('DejaVuSans-Bold.ttf')
    if not regular.is_file() or not bold.is_file():raise ArtifactError('font_unsupported')
    pdfmetrics.registerFont(TTFont('Weave',str(regular)));pdfmetrics.registerFont(TTFont('WeaveBold',str(bold)))
    supported=pdfmetrics.getFont('Weave').face.charToGlyph
    if any(not c.isspace() and ord(c) not in supported for c in str(model)):raise ArtifactError('font_unsupported')
    styles=getSampleStyleSheet()
    styles.add(ParagraphStyle('WeaveBody',fontName='Weave',fontSize=9.5,leading=13.5,spaceAfter=7,wordWrap='LTR',splitLongWords=1))
    styles.add(ParagraphStyle('WeaveBullet',parent=styles['WeaveBody'],leftIndent=12,bulletIndent=2,firstLineIndent=0))
    styles.add(ParagraphStyle('WeaveCell',fontName='Weave',fontSize=8.2,leading=10.4,wordWrap='LTR',splitLongWords=1,spaceAfter=0))
    styles.add(ParagraphStyle('WeaveHeading',fontName='WeaveBold',fontSize=14,leading=18,spaceBefore=12,spaceAfter=7,keepWithNext=1))
    styles.add(ParagraphStyle('WeaveTitle',fontName='WeaveBold',fontSize=20,leading=25,spaceAfter=12))
    def paragraph(value,style='WeaveBody'):
        return Paragraph(escape(str(value)).replace('\n','<br/>'),styles[style])
    def footer(canvas,doc):
        canvas.saveState();canvas.setFont('Weave',8);canvas.drawString(55,27,'WEAVE • human review required');canvas.drawRightString(doc.pagesize[0]-55,27,'Page '+str(doc.page));canvas.restoreState()
    def widths(headers,rows,available):
        return [value*72 for value in _column_widths([str(h) for h in headers],[[str(v) for v in row] for row in rows],available/72)]
    def table_flowable(block,available):
        values=[[paragraph(v,'WeaveCell') for v in row] for row in [block['headers']]+block['rows']]
        table=LongTable(values,colWidths=widths(block['headers'],block['rows'],available),repeatRows=1,splitByRow=1)
        table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#E8E5F4')),('VALIGN',(0,0),(-1,-1),'TOP'),('GRID',(0,0),(-1,-1),.3,colors.HexColor('#BBBBBB')),('LEFTPADDING',(0,0),(-1,-1),4),('RIGHTPADDING',(0,0),(-1,-1),4),('TOPPADDING',(0,0),(-1,-1),3),('BOTTOMPADDING',(0,0),(-1,-1),3)]))
        return table
    portrait=(595.28,841.89);landscape=(841.89,595.28)
    output=BytesIO()
    doc=BaseDocTemplate(output,pagesize=portrait,leftMargin=55,rightMargin=55,topMargin=48,bottomMargin=48,title=model['title'],author='Weave',subject='Generated working output; human review required')
    doc.addPageTemplates([
        PageTemplate(id='portrait',frames=[Frame(55,48,portrait[0]-110,portrait[1]-96,id='portrait')],pagesize=portrait,onPage=footer),
        PageTemplate(id='landscape',frames=[Frame(42,42,landscape[0]-84,landscape[1]-84,id='landscape')],pagesize=landscape,onPage=footer),
    ])
    story=[paragraph(model['title'],'WeaveTitle'),paragraph(model['notice'])]
    current='portrait'
    for item in sections(model):
        wide=any(block.get('kind')=='table' and len(block.get('headers',[]))>5 for block in item['blocks'])
        target='landscape' if wide else 'portrait'
        if target!=current:
            story.extend([NextPageTemplate(target),PageBreak()]);current=target
        story.append(paragraph(item['title'],'WeaveHeading'))
        if item['title'] in {'Coverage notes','References','Appendix — technical record'}:
            story.append(paragraph('These are supporting records; the primary answer is above.','WeaveBody'))
        for block in item['blocks']:
            if block['kind']=='table':
                available=(landscape[0] if current=='landscape' else portrait[0])- (84 if current=='landscape' else 110)
                story.extend([table_flowable(block,available),Spacer(1,8)])
            elif block['kind']=='heading':story.append(paragraph(block['text'],'WeaveHeading'))
            elif block['kind']=='bullet':story.append(Paragraph('• '+escape(str(block['text'])).replace('\n','<br/>'),styles['WeaveBullet']))
            else:story.append(paragraph(block['text']))
    if current!='portrait':
        story.extend([NextPageTemplate('portrait'),PageBreak()])
    doc.build(story);return output.getvalue()


def verify(kind,raw):
    if not raw or len(raw)>MAX_BYTES:raise ArtifactError('output_limit')
    if kind=='docx':
        from docx import Document
        if not Document(BytesIO(raw)).paragraphs:raise ArtifactError('render_failed')
    elif kind=='xlsx':
        from openpyxl import load_workbook
        book=load_workbook(BytesIO(raw),data_only=False,keep_links=False)
        for sheet in book:
            for row in sheet:
                for cell in row:
                    if cell.data_type=='f' and not (sheet.title=='Overview' and cell.coordinate=='B6' and re.fullmatch(r"=COUNTA\('Evidence'!A2:A\d+\)",cell.value)):raise ArtifactError('render_failed')
                    if cell.hyperlink:raise ArtifactError('render_failed')
    elif kind=='pptx':
        from pptx import Presentation
        if not 1<=len(Presentation(BytesIO(raw)).slides)<=60:raise ArtifactError('render_failed')
    elif kind=='pdf':
        from pypdf import PdfReader
        reader=PdfReader(BytesIO(raw),strict=True)
        if not 1<=len(reader.pages)<=100 or reader.is_encrypted:raise ArtifactError('output_limit')
    elif kind=='email':
        message=BytesParser(policy=policy.default).parsebytes(raw)
        if message['X-Unsent']!='1' or not message['Subject'] or not message.get_content():raise ArtifactError('render_failed')
    if kind in ('docx','xlsx','pptx'):
        from zipfile import ZipFile
        with ZipFile(BytesIO(raw)) as archive:
            if archive.testzip() is not None or any('vbaProject' in name or 'externalLink' in name for name in archive.namelist()):raise ArtifactError('render_failed')


def render(model,kind,to=None):
    if kind=='email':
        data=email_content(model,to);message=EmailMessage(policy=policy.SMTP);message['Subject']=data['subject'];message['X-Unsent']='1'
        if to:message['To']=to
        message['X-Weave-Verification-Notes-B64']=base64.urlsafe_b64encode(data['verification_notes'][:3000].encode('utf-8')).decode('ascii')
        message.set_content(data['body']);raw=message.as_bytes()
    else:raw={'docx':render_docx,'xlsx':render_xlsx,'pptx':render_pptx,'pdf':render_pdf}[kind](model)
    verify(kind,raw);return raw
