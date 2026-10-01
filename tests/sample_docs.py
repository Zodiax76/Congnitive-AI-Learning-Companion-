"""Generated study documents with real structure, for the document-intelligence tests and live runs.

lecture_notes_pdf() makes a three-page set of lecture notes. It has a running header, printed page
numbers, numbered headings, paragraphs, bulleted and numbered lists, a ruled table, a figure with a
caption, and a references section: everything the structure analysis has to find.
"""
import io

from fpdf import FPDF
from PIL import Image, ImageDraw

HEADER = "Computer Networks - Lecture Notes"


class _Notes(FPDF):
    def header(self):
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(120)
        self.cell(0, 8, HEADER, align="C", new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0)
        self.ln(2)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "", 9)
        self.set_text_color(120)
        self.cell(0, 8, f"Page {self.page_no()}", align="C")
        self.set_text_color(0)


def _diagram_png() -> bytes:
    img = Image.new("RGB", (600, 260), "white")
    d = ImageDraw.Draw(img)
    for i, name in enumerate(["Application", "Transport", "Network", "Link"]):
        d.rectangle([40, 20 + i * 58, 560, 66 + i * 58], outline="black", width=3)
        d.text((60, 34 + i * 58), name, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def lecture_notes_pdf() -> bytes:
    pdf = _Notes()
    pdf.set_title("Computer Networks: Transport Layer")
    pdf.set_author("Dr. Mehta")
    pdf.set_auto_page_break(True, margin=20)

    def h1(text):
        pdf.set_font("Helvetica", "B", 17)
        pdf.multi_cell(0, 9, text, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

    def h2(text):
        pdf.set_font("Helvetica", "B", 13)
        pdf.multi_cell(0, 7, text, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)

    def para(text):
        pdf.set_font("Helvetica", "", 11)
        pdf.multi_cell(0, 5.5, text, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)

    def items(lines, numbered=False):
        pdf.set_font("Helvetica", "", 11)
        for n, line in enumerate(lines, 1):
            pdf.set_x(pdf.l_margin + 5)
            pdf.multi_cell(0, 5.5, f"{n}. {line}" if numbered else f"- {line}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)

    pdf.add_page()
    h1("1 Introduction to the Transport Layer")
    para("The transport layer provides end-to-end communication between processes running on different hosts. "
         "It sits above the network layer and below the application layer in the protocol stack.")
    para("Two transport protocols dominate the Internet: TCP, which is connection-oriented and reliable, and UDP, "
         "which is connectionless and offers no delivery guarantee.")
    h2("1.1 Services of the transport layer")
    items(["Multiplexing and demultiplexing of application data",
           "Reliable delivery with acknowledgements and retransmission",
           "Flow control so a fast sender does not overwhelm a slow receiver"])
    pdf.image(io.BytesIO(_diagram_png()), w=110)
    pdf.ln(2)
    pdf.set_font("Helvetica", "I", 10)
    pdf.multi_cell(0, 5, "Figure 1: The layers of the Internet protocol stack.", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.add_page()
    h1("2 TCP and UDP Compared")
    para("TCP establishes a connection with a three-way handshake before any data is sent. The handshake "
         "synchronises the sequence numbers that both sides use to order and acknowledge segments.")
    h2("2.1 Steps of the three-way handshake")
    items(["The client sends a SYN segment with its initial sequence number.",
           "The server replies with SYN-ACK, acknowledging the client and sending its own sequence number.",
           "The client sends an ACK, and the connection is established."], numbered=True)
    pdf.set_font("Helvetica", "B", 10)
    with pdf.table(col_widths=(40, 60, 60), text_align="LEFT") as table:
        for row in [("Property", "TCP", "UDP"), ("Connection", "Connection-oriented", "Connectionless"),
                    ("Reliability", "Acknowledged, retransmitted", "Best effort"),
                    ("Ordering", "In order", "No ordering"), ("Header size", "20 bytes", "8 bytes")]:
            r = table.row()
            for cell in row:
                r.cell(cell)
                pdf.set_font("Helvetica", "", 10)
    pdf.ln(3)
    pdf.set_font("Helvetica", "I", 10)
    pdf.multi_cell(0, 5, "Table 1: TCP and UDP compared.", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    para("UDP suits applications such as video calls and DNS lookups, where low delay matters more than "
         "perfect delivery.")

    pdf.add_page()
    h1("3 Flow Control and Congestion Control")
    para("Flow control protects the receiver: the receive window tells the sender how many bytes it may send "
         "before waiting for an acknowledgement.")
    para("Congestion control protects the network. TCP starts slowly, grows its congestion window while "
         "acknowledgements arrive, and halves it when it detects loss.")
    h1("References")
    pdf.set_font("Helvetica", "", 10)
    for ref in ["[1] Kurose, J. and Ross, K. Computer Networking: A Top-Down Approach. 8th ed. Pearson, 2021.",
                "[2] Postel, J. Transmission Control Protocol. RFC 793, 1981.",
                "[3] Tanenbaum, A. and Wetherall, D. Computer Networks. 5th ed. Pearson, 2011."]:
        pdf.multi_cell(0, 5, ref, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1.5)
    return bytes(pdf.output())


if __name__ == "__main__":
    import sys

    open(sys.argv[1] if len(sys.argv) > 1 else "lecture_notes.pdf", "wb").write(lecture_notes_pdf())
