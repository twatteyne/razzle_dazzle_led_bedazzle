import sys

out = sys.argv[1]
pins = {
    1: "NC", 2: "5V (VRPI)", 3: "SDA_RPI · P0.26", 4: "5V (VRPI)", 5: "SCL_RPI · P0.23", 6: "GND",
    7: "NC", 8: "TXD · P0.15", 9: "GND", 10: "RXD · P0.19", 11: "NC", 12: "RESET",
    13: "NC", 14: "GND", 15: "GPIO_RPI · P0.28", 16: "NC", 17: "NC", 18: "NC",
    19: "SPI1_MOSI · P0.27", 20: "GND", 21: "SPI1_MISO · P0.07", 22: "NC",
    23: "SPI1_CLK · P0.31", 24: "CS_RPI · P0.30", 25: "GND", 26: "NC",
}
use = {4: ("#d62828", "◄ 5 V from LED supply (+)"),
       6: ("#2a9d3a", "◄ GND from LED supply (−)"),
       5: ("#1d7fd1", "LED_DATA to 74AHCT125 ◄")}

W, top, dy = 860, 70, 30
xo, xe = 380, 420  # odd / even pin columns
s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{top + 13 * dy + 60}" '
     f'font-family="Helvetica, Arial, sans-serif" font-size="14">',
     f'<rect width="100%" height="100%" fill="#ffffff"/>',
     f'<text x="{W/2}" y="30" text-anchor="middle" font-size="18" font-weight="bold">'
     f'DWM3001CDK header J10 (Raspberry Pi compatible), pin numbering</text>',
     f'<rect x="{xo-22}" y="{top-22}" width="{xe-xo+44}" height="{13*dy+14}" rx="6" fill="#2b2b2b"/>']
for row in range(13):
    y = top + row * dy
    for pin, x, side in ((2 * row + 1, xo, -1), (2 * row + 2, xe, 1)):
        color, note = use.get(pin, (None, None))
        shape = (f'<rect x="{x-9}" y="{y-9}" width="18" height="18" fill="#d4af37"/>' if pin == 1
                 else f'<circle cx="{x}" cy="{y}" r="9" fill="#d4af37"/>')
        s.append(shape)
        if color:
            s.append(f'<circle cx="{x}" cy="{y}" r="13" fill="none" stroke="{color}" stroke-width="4"/>')
        num_x = x + side * 32
        anchor = "start" if side > 0 else "end"
        s.append(f'<text x="{num_x}" y="{y+5}" text-anchor="{anchor}" font-weight="bold">{pin}</text>')
        lab_x = x + side * 62
        weight = "bold" if color else "normal"
        fill = color or "#555555"
        label = pins[pin] + (f"   {note}" if note and side > 0 else "")
        if note and side < 0:
            label = f"{note}   " + pins[pin]
        s.append(f'<text x="{lab_x}" y="{y+5}" text-anchor="{anchor}" fill="{fill}" font-weight="{weight}">{label}</text>')
s.append(f'<text x="{W/2}" y="{top + 13*dy + 30}" text-anchor="middle" fill="#555555">'
         f'Pin 1 is the square pad. Odd pins in one column, even pins in the other.</text>')
s.append('</svg>')
open(out, "w", encoding="utf-8").write("\n".join(s))
print("wrote", out)
