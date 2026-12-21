const VIRTUAL_FREE_TRANSFER_MAP = {};
const VIRTUAL_TRANSFER_MAP = {
    "B13": ["R21"],
    "R21": ["B13"],
    "B14": ["R22"],
    "R22": ["B14"],
    "B15": ["R23"],
    "R23": ["B15"],
    "B16": ["R24"],
    "R24": ["B16"],
    "B03": ["C02"],
    "C02": ["B03"],
    "B04": ["C01"],
    "C01": ["B04"],
    "B07": ["R15"],
    "R15": ["B07"],
    "B10": ["R19"],
    "R19": ["B10"],
    "B11": ["R20"],
    "R20": ["B11"]
};
const VIRTUAL_FREE_CONNECT_LINES = [];
const VIRTUAL_CONNECT_LINES = [
    {"from":"B13","to":"R21","fromLine":"BUS","toLine":"L2","offsetFrom":{"x":0,"y":0},"offsetTo":{"x":0,"y":0}},
    {"from":"B14","to":"R22","fromLine":"BUS","toLine":"L2","offsetFrom":{"x":0,"y":0},"offsetTo":{"x":0,"y":0}},
    {"from":"B15","to":"R23","fromLine":"BUS","toLine":"L2","offsetFrom":{"x":0,"y":0},"offsetTo":{"x":0,"y":0}},
    {"from":"B16","to":"R24","fromLine":"BUS","toLine":"L2","offsetFrom":{"x":0,"y":0},"offsetTo":{"x":0,"y":0}},
    {"from":"C02","to":"B03","fromLine":"COUNTY","toLine":"BUS","offsetFrom":{"x":0,"y":0},"offsetTo":{"x":0,"y":0}},
    {"from":"C01","to":"B04","fromLine":"COUNTY","toLine":"BUS","offsetFrom":{"x":0,"y":0},"offsetTo":{"x":0,"y":0}},
    {"from":"R15","to":"B07","fromLine":"L1","toLine":"BUS","offsetFrom":{"x":0,"y":0},"offsetTo":{"x":0,"y":0}},
    {"from":"B10","to":"R19","fromLine":"BUS","toLine":"L2","offsetFrom":{"x":0,"y":0},"offsetTo":{"x":0,"y":0}},
    {"from":"B11","to":"R20","fromLine":"BUS","toLine":"L2","offsetFrom":{"x":0,"y":0},"offsetTo":{"x":0,"y":0}}
];
