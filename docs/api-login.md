# 舞战纪登录接口（逆向 + 实测记录）

> 来源：官方 App `com.shenghuayule.dancebattle` 的 uni-app 包
> （`assets/apps/__UNI__B06D81E/www/app-service.js`）静态分析，2026-12-21 对接口做了只读探测。
> 报文里的手机号一律用占位符，实际测试用的是运营商保留的测试号段。

## 0. 公共约定

| 项 | 值 |
|---|---|
| API 根 | `https://message.shenghuayule.com` |
| 产品线参数 | 每个请求自动补 `productCategory=504`（舞战纪） |
| 认证头 | `userId: <用户ID>`、`token: <登录 token>` |
| 内容类型 | `content-type: application/json;charset=UTF-8` |
| 未登录 | HTTP 200 + `{"code":401,"msg":"Token Expired"}` |

业务码约定：`code: 0` 成功，非 0 失败；`400` 用户不存在；`401` 未登录。

## 1. 手机号 + 短信验证码（唯一可自动化的登录路径）

### 1.1 发短信

```
GET /user/resendCode?phone=<手机号>
```

实测：`{"code":0,"msg":""}`。

**关键**：这个接口不校验图形码前置。官方 App 里的图形码是前端流程约束，
服务端没强制，所以登录可以压成「发短信 → 填码」两步。

### 1.2 换取 token

```
POST /user/mobileLogin?phone=<手机号>&code=<短信码>&productCategory=504[&appVersion=<版本>]
Content-Type: application/x-www-form-urlencoded
（无 body）
```

实测（假号）：

```json
{"code":400,"msg":"用户不存在或未绑定号码！"}
```

注意顺序：**先校验手机号是否注册，再校验验证码**，所以假号直接返回 400。

成功结构（从 App 代码还原）：

```json
{"code": 0,
 "data": {"token": "…", "id": 123456, "UserID": 123456,
          "displayName": "…", "headImgUrl": "…", "banTime": null}}
```

封禁时 `data.token` 缺失、`data.banTime` 有值（形如 `2026-12-31 00:00:00`）。

`appVersion` 可省略——实测不带也能正常调。

### 1.3 图形码（可选兜底）

```
GET /user/getCaptcha?phone=<手机号>
→ {"code":0,"msg":"","data":"<base64 PNG>"}     # 4 位数字

GET /user/checkCaptcha?phone=<手机号>&uuid=<图形码>
→ 错误时：{"code":1,"msg":"图形验证码错误！"}    # 正确时走 200 且无 msg
```

> 注：`checkCaptcha` 的 `uuid` 参数传的就是用户输入的图形码文本，不是 uuid。

## 2. 微信登录（插件做不了）

```
POST /wxapi/appWXLogin?productCategory=504&appVersion=<版本>
Content-Type: application/x-www-form-urlencoded

openId=<微信 openid>&accessToken=<微信 access_token>
```

`openId` / `accessToken` 来自客户端微信 SDK（`uni.login({provider:"weixin"})`），
不是网页 OAuth 的 `code`。没有 AppSecret 和登记域名，第三方无法复现；
空 body 实测 HTTP 500。

相关：`POST /wxapi/registerUser?productCategory=504&code=&appid=&getInfoByAuth=&state=`
是公众号网页授权注册，同样依赖登记域名。

## 3. Apple 登录（插件做不了）

```
POST /user/appleLogin?clientId=<apple openId>&productCategory=504&appVersion=<版本>
```

## 4. App 扫码登录（不是登录入口）

```
GET /user/appLogin?key=<二维码内容>
```

实测未登录：`{"code":401,"msg":"Token Expired"}` —— 说明调用前必须已登录。

App 侧逻辑（`pages/test` 的 WebView 消息回调）：

```js
if ("scanCode" == type) {
  if (getUserProperty("UserID") <= 0)
      showModal("需要登录才能使用扫码功能，请先登录!");
  uni.scanCode({onlyFromCamera: true, success: e => loginByScan(e.result)})
}
```

方向是「App 去扫别人的码」，且要求已登录，所以它**不是**登录入口。
App 里另外两个二维码也不是：`pages/qrcode` 是机台排队的门店码（静态图），
`pages/wxQrcode` 是关注公众号的码。

## 5. 对照：舞立方为什么能扫码

舞立方（同一家 shenghuayule）服务端开放了「申请码」接口，走 OAuth2 设备码模式：

```
GET https://dancedemo.shenghuayule.com/Dance/api/Common/GetQrCode?id=
→ {"ID": "...", "QrcodeUrl": "https://mp.weixin.qq.com/cgi-bin/showqrcode?ticket=...",
   "ExpireTime": "...", "UserID": 0}

POST https://dancedemo.shenghuayule.com/Dance/token
client_type=qrcode&grant_type=client_credentials&client_id=<ID>
→ 未扫码 HTTP 400 {"error":"unauthorized_client"}
→ 已扫码 HTTP 200 {access_token, userId, expires}
```

`QrcodeUrl` 是微信公众号带参二维码，扫码后由公众号后台把 openid 绑到 `ID` 上。

**舞战纪缺的就是这一步**：151 条请求里没有「申请码」接口，只有消费端的
`/user/appLogin?key=`。技术栈同源，入口没开放。
