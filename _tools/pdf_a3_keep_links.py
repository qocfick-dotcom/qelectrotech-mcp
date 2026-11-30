"""Fit QET PDFs on A3 landscape while preserving internal GoTo/FitR links.

Supports unrotated, uncropped QET PDFs. Unknown link actions fail explicitly.
Does not modify the input. Requires PyMuPDF in the selected Python runtime.
"""
from __future__ import annotations
import argparse
import json
import math
import re
from pathlib import Path
import fitz


def resize_pdf(source: Path, target: Path) -> dict:
    source=Path(source).resolve();target=Path(target).resolve()
    if source==target:raise ValueError('Input and output must be different files')
    src=fitz.open(source);out=fitz.open()
    width,height=420/25.4*72,297/25.4*72
    source_pages={src.page_xref(i):i for i in range(len(src))}
    transforms=[]
    for p in src:
        if p.rotation or p.cropbox!=p.mediabox:
            raise ValueError('Rotated or cropped PDF requires a separately verified coordinate transform')
        if abs(p.mediabox.x0)>0.001 or abs(p.mediabox.y0)>0.001:
            raise ValueError('Non-zero PDF media origin is unsupported')
        scale=min(width/p.rect.width,height/p.rect.height)
        transforms.append((scale,(width-p.rect.width*scale)/2,(height-p.rect.height*scale)/2))
        dst=out.new_page(width=width,height=height)
        dst.show_pdf_page(dst.rect,src,p.number,keep_proportion=True)

    def rect_to_new(rect,page):
        s,dx,dy=transforms[page];r=fitz.Rect(rect)
        return fitz.Rect(r.x0*s+dx,r.y0*s+dy,r.x1*s+dx,r.y1*s+dy)

    input_count=0;preserved=0
    for p in src:
        for link in p.get_links():
            input_count+=1
            rect=rect_to_new(link['from'],p.number)
            raw=src.xref_object(link['xref']) if link.get('xref') else ''
            match=re.search(r'/D\s*\[\s*(\d+)\s+0\s+R\s*/FitR\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s*\]',raw)
            if re.search(r'/S\s*/GoTo\b',raw) and match:
                ref=int(match[1])
                if ref not in source_pages:raise ValueError(f'Link has unknown target page object {ref}')
                page=source_pages[ref];left,bottom,right,top=map(float,match.groups()[1:])
                h=src[page].rect.height
                dest=rect_to_new(fitz.Rect(left,h-top,right,h-bottom),page)
                values=[*rect,*dest]
                if not all(math.isfinite(x) for x in values):raise ValueError('Invalid link geometry')
                # PDF native rectangles use bottom-left coordinates. Preserve FitR
                # so clicking frames the destination component, not only the page.
                annot=out.get_new_xref()
                contents=(f'<< /Type /Annot /Subtype /Link /Rect [{rect.x0:.6f} {height-rect.y1:.6f} {rect.x1:.6f} {height-rect.y0:.6f}] '
                          f'/Border [0 0 0] /A << /Type /Action /S /GoTo /D [{out.page_xref(page)} 0 R /FitR '
                          f'{dest.x0:.6f} {height-dest.y1:.6f} {dest.x1:.6f} {height-dest.y0:.6f}] >> >>')
                out.update_object(annot,contents)
                pgref=out.page_xref(p.number)
                kind,old=out.xref_get_key(pgref,'Annots')
                if kind=='null':old='[]'
                if not old.strip().endswith(']'):raise ValueError('Unexpected Annots storage')
                out.xref_set_key(pgref,'Annots',old.rstrip()[:-1]+f' {annot} 0 R ]')
            elif link['kind']==fitz.LINK_GOTO:
                page=link['page']
                if not 0<=page<len(out):raise ValueError('GoTo page out of range')
                s,dx,dy=transforms[page];point=link.get('to',fitz.Point(0,0))
                out[p.number].insert_link({'kind':fitz.LINK_GOTO,'from':rect,'page':page,'to':fitz.Point(point.x*s+dx,point.y*s+dy),'zoom':link.get('zoom',0)})
            elif link['kind']==fitz.LINK_URI:
                out[p.number].insert_link({'kind':fitz.LINK_URI,'from':rect,'uri':link['uri']})
            else:
                raise ValueError(f'Unsupported link action on PDF page {p.number+1}: {link["kind"]}')
            preserved+=1
    out.set_metadata({k:v for k,v in src.metadata.items() if k in {'title','author','subject','keywords','creator','producer','creationDate','modDate'} and v})
    toc=src.get_toc(simple=True)
    if toc:out.set_toc(toc)
    target.parent.mkdir(parents=True,exist_ok=True)
    out.save(target,garbage=4,deflate=True);out.close();src.close()
    with fitz.open(target) as check:
        output_count=sum(len(p.get_links()) for p in check)
        if output_count!=input_count:raise RuntimeError(f'Link loss: {input_count} -> {output_count}')
        result={'pages':len(check),'paper_mm':[420,297],'input_links':input_count,'output_links':output_count,'preserved':preserved,'output':str(target)}
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args()
    print(json.dumps(resize_pdf(args.input,args.output),ensure_ascii=False))


if __name__=='__main__':main()
