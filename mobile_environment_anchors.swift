// Local-only recognition of the small set of controls used by environment preflight.
import Foundation
import Vision
import ImageIO
let data = FileHandle.standardInput.readDataToEndOfFile()
guard let src = CGImageSourceCreateWithData(data as CFData,nil),
      let image = CGImageSourceCreateImageAtIndex(src,0,nil) else { exit(2) }
let w=image.width,h=image.height
var rows=[[String:Any]]()
func add(_ name:String,_ box:CGRect) {
    rows.append(["name":name,"bounds":[Int(box.minX*CGFloat(w)),Int((1-box.maxY)*CGFloat(h)),Int(box.maxX*CGFloat(w)),Int((1-box.minY)*CGFloat(h))]])
}
let known=["有未保存的修改，立即生效？","立即生效","手机一键登录","获取验证码","请输入验证码","退出切换","首页","立即登录","验证码登录","手机号登录","我的","设置","版本","退出登录","我的下载","打印审核","隐私","清理缓存空间","接口与网页环境","正式","测试","网页预发布","测试环境","预发版环境","开启调试","请输入密码","开发者设置","我的设备","打印记录"]
let text=VNRecognizeTextRequest()
text.recognitionLevel = .accurate
text.recognitionLanguages=["zh-Hans","en-US"]
text.usesLanguageCorrection=false
let codes=VNDetectBarcodesRequest()
codes.symbologies=[.qr]
try VNImageRequestHandler(cgImage:image).perform([text,codes])
for result in text.results ?? [] {
    guard let candidate=result.topCandidates(1).first else { continue }
    let s=candidate.string.replacingOccurrences(of:" ",with:"")
    if s.contains("正式测试网页预发布") {
        for name in ["正式","测试","网页预发布"] {
            if let range=candidate.string.range(of:name),let box=try? candidate.boundingBox(for:range) { add(name,box.boundingBox) }
        }
        continue
    }
    for name in known where s==name || (name=="请输入密码" && s.contains("开发者模式")) {
        add(name,result.boundingBox)
    }
    for host in ["print.wisebeginner3d.com","pre-threejsview.wisebeginner3d.com","qa-print.wisebeginner3d.com","qa-threejsview.wisebeginner3d.com","mobile3dh5.wisebeginner3d.com"]
        where s.lowercased().contains("https://"+host+"/") { add("https://"+host+"/",result.boundingBox) }
}
for code in codes.results ?? [] {add("二维码",code.boundingBox)}
FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject:rows))
