/**
 * CGo OpenMap - 黎安试验区 车站数据
 * rings: 按原 PDF 叠放的每个线路圆环（dx/dy 相对本站基准点）；busStop: 橙色公交站圆点。
 */

const stationsData = {
  "R01": {
    "type": "dot",
    "x": 151.66,
    "y": 259.787,
    "cn": "思源<br><sub>(公共教学服务中心北)</sub>",
    "en": "Siyuan",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -15.0
    },
    "rings": [
      {
        "lid": "TEACHER",
        "color": "#CA1A1A",
        "dx": 0,
        "dy": -10.017
      },
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0.483
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 9.533
      }
    ]
  },
  "R02": {
    "type": "dot",
    "x": 317.65,
    "y": 259.787,
    "cn": "海洋信息中心",
    "en": "Marine Data Information Center",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -12.0
    },
    "rings": [
      {
        "lid": "TEACHER",
        "color": "#CA1A1A",
        "dx": 0,
        "dy": -10.017
      },
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0.483
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 9.533
      }
    ]
  },
  "R03": {
    "type": "dot",
    "x": 502.34,
    "y": 259.787,
    "cn": "中传专享楼",
    "en": "CUC Exclusive Building",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -12.0
    },
    "rings": [
      {
        "lid": "TEACHER",
        "color": "#CA1A1A",
        "dx": 0,
        "dy": -10.017
      },
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0.483
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 9.533
      }
    ]
  },
  "R04": {
    "type": "dot",
    "x": 599.56,
    "y": 259.79,
    "cn": "公共教学楼",
    "en": "Public Teaching Building",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 12
    },
    "rings": [
      {
        "lid": "TEACHER",
        "color": "#CA1A1A",
        "dx": 0,
        "dy": -10.017
      },
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0.483
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 9.533
      }
    ]
  },
  "R05": {
    "type": "dot",
    "x": 669.85,
    "y": 259.787,
    "cn": "公共实验楼",
    "en": "Public Laboratory Building",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -12.0
    },
    "rings": [
      {
        "lid": "TEACHER",
        "color": "#CA1A1A",
        "dx": 0,
        "dy": -10.017
      },
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0.483
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 9.533
      }
    ]
  },
  "R06": {
    "type": "dot",
    "x": 776.5,
    "y": 259.787,
    "cn": "北体专享楼",
    "en": "BSU Exclusive Building",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -12.0
    },
    "rings": [
      {
        "lid": "TEACHER",
        "color": "#CA1A1A",
        "dx": 0,
        "dy": -10.017
      },
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0.483
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 9.533
      }
    ]
  },
  "R07": {
    "type": "dot",
    "x": 844.59,
    "y": 259.787,
    "cn": "综合体育中心游泳馆",
    "en": "Natatorium of<br>Complex Sports Gymnasium",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 10.0
    },
    "rings": [
      {
        "lid": "TEACHER",
        "color": "#CA1A1A",
        "dx": 0,
        "dy": -10.017
      },
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0.483
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 9.533
      }
    ]
  },
  "R08": {
    "type": "dot",
    "x": 925.77,
    "y": 264.79499999999996,
    "cn": "大学生活动中心",
    "en": "Student Activity Center",
    "align": "top",
    "offset": {
      "x": -22,
      "y": -6
    },
    "rings": [
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": -4.525
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 4.525
      }
    ]
  },
  "R09": {
    "type": "dot",
    "x": 949.01,
    "y": 320.7,
    "cn": "自强路<br>(大墩村北口)",
    "en": "Ziqiang Road<br>(Dadun North)",
    "align": "right",
    "offset": {
      "x": 8,
      "y": -4
    },
    "rings": [
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 4.89,
        "dy": 0
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": -4.89,
        "dy": 0
      }
    ]
  },
  "R10": {
    "type": "dot",
    "x": 489.38,
    "y": 376.96,
    "cn": "立德路<br>(教师公寓北)",
    "en": "Lide Road<br>(Faculty Apartment North)",
    "align": "right",
    "offset": {
      "x": 8,
      "y": 0
    },
    "rings": [
      {
        "lid": "TEACHER",
        "color": "#CA1A1A",
        "dx": -5.455,
        "dy": 0
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 5.455,
        "dy": 0
      }
    ]
  },
  "R11": {
    "type": "dot",
    "x": 376.57,
    "y": 306.49,
    "cn": "会堂",
    "en": "Auditorium",
    "align": "right",
    "offset": {
      "x": 8,
      "y": 0
    },
    "rings": [
      {
        "lid": "L1",
        "color": "#093866",
        "dx": -4.885,
        "dy": 0
      },
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 4.885,
        "dy": 0
      }
    ]
  },
  "R12": {
    "type": "dot",
    "x": 371.22,
    "y": 393.31,
    "cn": "1 号食堂",
    "en": "Student Canteen 1",
    "align": "left",
    "offset": {
      "x": -4,
      "y": 0
    },
    "rings": [
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R13": {
    "type": "dot",
    "x": 317.65,
    "y": 344.24,
    "cn": "双创中心",
    "en": "Innovation and<br>Entrepreneurship Center",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -2
    },
    "rings": [
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R14": {
    "type": "dot",
    "x": 233.17,
    "y": 344.24,
    "cn": "生活三区",
    "en": "Student Accommodation<br>Area III",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -2
    },
    "rings": [
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R15": {
    "type": "dot",
    "x": 115.2,
    "y": 344,
    "cn": "明德<br>(公共教学服务中心南)",
    "en": "Mingde",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 2
    },
    "rings": [
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R16": {
    "type": "dot",
    "x": 432.68,
    "y": 344.24,
    "cn": "生活一区 2 号门",
    "en": "No.2 Gate of Student<br>Accommodation Area I",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 2
    },
    "rings": [
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R17": {
    "type": "dot",
    "x": 599.55,
    "y": 344.24,
    "cn": "生活二区 2 号门",
    "en": "No.2 Gate of Student<br>Accommodation Area II",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 2
    },
    "rings": [
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R18": {
    "type": "dot",
    "x": 726.63,
    "y": 344.24,
    "cn": "8 号食堂",
    "en": "Student Canteen 8",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 2
    },
    "rings": [
      {
        "lid": "L1",
        "color": "#093866",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R19": {
    "type": "dot",
    "x": 195.17,
    "y": 165.67,
    "cn": "北邮专享楼",
    "en": "BUPT Exclusive Building",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -2
    },
    "rings": [
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R20": {
    "type": "dot",
    "x": 292.92,
    "y": 165.67,
    "cn": "电科专享楼",
    "en": "UESTC Exclusive Building",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -2
    },
    "rings": [
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R21": {
    "type": "dot",
    "x": 461.81,
    "y": 165.67,
    "cn": "体育场",
    "en": "Stadium",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -2
    },
    "rings": [
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R22": {
    "type": "dot",
    "x": 599.55,
    "y": 165.67,
    "cn": "图书馆",
    "en": "Library",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -2
    },
    "rings": [
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R23": {
    "type": "dot",
    "x": 701.28,
    "y": 165.67,
    "cn": "民大专享楼",
    "en": "MUC Exclusive Building",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -2
    },
    "rings": [
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "R24": {
    "type": "dot",
    "x": 776.5,
    "y": 165.67,
    "cn": "黎安书院",
    "en": "Li’an Academy",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -2
    },
    "rings": [
      {
        "lid": "L2",
        "color": "#89B929",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "C01": {
    "type": "dot",
    "x": 432.68,
    "y": 420.23,
    "cn": "生活一区 1 号门",
    "en": "No.1 Gate of Student<br>Accommodation Area I",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 1.8
    },
    "rings": [
      {
        "lid": "COUNTY",
        "color": "#FFE200",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "C02": {
    "type": "dot",
    "x": 599.55,
    "y": 420.23,
    "cn": "生活二区 1 号门",
    "en": "No.1 Gate of Student<br>Accommodation Area II",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 1.8
    },
    "rings": [
      {
        "lid": "COUNTY",
        "color": "#FFE200",
        "dx": 0,
        "dy": 0
      }
    ]
  },
  "B01": {
    "type": "dot",
    "x": 949.01,
    "y": 343.26,
    "cn": "大墩村",
    "en": "Daduncun",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B02": {
    "type": "dot",
    "x": 844.59,
    "y": 343.26,
    "cn": "综合体育馆",
    "en": "Complex Sports Gymnasium",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B03": {
    "type": "dot",
    "x": 599.56,
    "y": 410.32,
    "cn": "学生生活二区",
    "en": "Student Accommodation Area II",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -1.2
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B04": {
    "type": "dot",
    "x": 432.68,
    "y": 410.32,
    "cn": "学生生活一区",
    "en": "Student Accommodation Area I",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -1.2
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B05": {
    "type": "dot",
    "x": 233.17,
    "y": 410.32,
    "cn": "学生生活三区",
    "en": "Student Accommodation Area III",
    "align": "top",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B06": {
    "type": "dot",
    "x": 190.97,
    "y": 410.32,
    "cn": "综合能源 2 号能源站",
    "en": "Complex Energy Station #2",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B07": {
    "type": "dot",
    "x": 115,
    "y": 334.35,
    "cn": "公共教学服务中心",
    "en": "Public Education Service Center",
    "align": "top-right",
    "offset": {
      "x": -22,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B08": {
    "type": "dot",
    "x": 21.09,
    "y": 303.99,
    "cn": "文体中心",
    "en": "Cultural and Sports Center",
    "align": "right",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B09": {
    "type": "dot",
    "x": 54.55,
    "y": 176,
    "cn": "南湾村路口",
    "en": "Nanwan Village Crossing",
    "align": "top",
    "offset": {
      "x": 0,
      "y": -1.2
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B10": {
    "type": "dot",
    "x": 195.17,
    "y": 175.51,
    "cn": "北京邮电大学",
    "en": "BUPT",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B11": {
    "type": "dot",
    "x": 292.92,
    "y": 175.51,
    "cn": "电子科技大学",
    "en": "UESTC",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B12": {
    "type": "dot",
    "x": 419.14,
    "y": 175.51,
    "cn": "中国传媒大学",
    "en": "CUC",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B13": {
    "type": "dot",
    "x": 461.81,
    "y": 175.51,
    "cn": "滨海体育场",
    "en": "Seaside Stadium",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B14": {
    "type": "dot",
    "x": 599.56,
    "y": 175.51,
    "cn": "图书馆",
    "en": "Library",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B15": {
    "type": "dot",
    "x": 701.28,
    "y": 175.51,
    "cn": "中央民族大学",
    "en": "MUC",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B16": {
    "type": "dot",
    "x": 776.5,
    "y": 175.51,
    "cn": "北京体育大学",
    "en": "BSU",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B17": {
    "type": "dot",
    "x": 979.56,
    "y": 175.51,
    "cn": "东北林业大学",
    "en": "NEFU",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "B18": {
    "type": "dot",
    "x": 1029.83,
    "y": 175.51,
    "cn": "北京语言大学",
    "en": "BLCU",
    "align": "bottom",
    "offset": {
      "x": 0,
      "y": 0
    },
    "busStop": true,
    "color": "#F39700"
  },
  "station_5": {
      "x": 1063,
      "y": 176,
      "cn": "海韵广场 / 陵水火车站",
      "en": "Haiyun Plaza / Lingshui Railway Station",
      "align": "right",
      "type": "dot"
  },
  "station_6": {
      "x": 1063,
      "y": 344,
      "cn": "海韵广场 / 陵水火车站",
      "en": "Haiyun Plaza / Lingshui Railway Station",
      "align": "right",
      "type": "dot"
  },
  "station_7": {
      "x": 1063,
      "y": 420,
      "cn": "海韵广场 / 陵水火车站",
      "en": "Haiyun Plaza / Lingshui Railway Station",
      "align": "right",
      "type": "dot"
  }
};
