// This guide is shipped with the web app. Examples are plain text, never executed here.
type Example = { label: string; code: string };
export type Step = {
  title: string;
  body: string;
  example?: Example;
  note?: string;
};
export type Topic = {
  id: string;
  title: string;
  intro: string;
  terms?: string;
  steps: Step[];
  tools?: string[];
  next?: string;
};

const cli = "uv run --project factory --locked factory";
const readmeCheck = JSON.stringify([
  [
    "python3",
    "-c",
    "print(open('README.md', encoding='utf-8').read().splitlines()[0])",
  ],
]);
const demoRepo = [
  "(",
  "  set -eu",
  "  repo=$(mktemp -d ../factory-demo.XXXXXX)",
  '  cd "$repo"',
  "  git init -q -b main",
  "  printf 'Factory demo\\n' > README.md",
  "  git add README.md",
  '  git -c user.name="Factory Demo" -c user.email=demo@example.invalid commit -qm "Initial README"',
  "  pwd -P",
  ")",
].join("\n");

export const topics: Topic[] = [
  {
    id: "start",
    title: "Chạy task đầu tiên",
    intro:
      "Thử toàn bộ quy trình với một repo nhỏ. Bạn sẽ chạy kiểm tra, đọc kết quả và nghiệm thu một task mà không gọi Codex.",
    terms:
      "quick start bắt đầu chạy thử miễn phí không tốn token kiểm tra baseline",
    tools: ["tasks"],
    next: "agents",
    steps: [
      {
        title: "Chuẩn bị một repo có README.md",
        body: "Cần quyền chủ dự án, worker đang chạy và Python 3 trên máy worker. Nếu đã kết nối repo nội bộ có README.md và lệnh kiểm tra ở bước 2, chuyển tới bước 3. Để tạo repo mẫu trên máy cá nhân, mở terminal tại thư mục gốc Agensh và chạy đoạn dưới đây.",
        example: { label: "Tạo repo mẫu", code: demoRepo },
        note: "Dòng cuối in đường dẫn tuyệt đối. Lệnh tạo một thư mục mới cạnh Agensh. Nếu dùng Compose hoặc root tùy chỉnh, xem mục Kết nối repository.",
      },
      {
        title: "Kết nối dự án",
        body: "Quản trị viên chọn **Kết nối dự án**, đặt tên **Factory demo**, dán đường dẫn vừa nhận và nhập **main** vào Base branch. Với repo riêng, dùng đường dẫn tuyệt đối và nhánh thực tế. Bỏ chọn bắt buộc PR cho bài thử này. Dán mẫu sau vào **Acceptance commands (JSON argv)** rồi xác nhận.",
        example: { label: "JSON kiểm tra README", code: readmeCheck },
        note: "Lệnh này chỉ đọc dòng đầu README.md. Khi làm việc thật, thay bằng bộ kiểm thử của repo. Chỉ dùng repo và lệnh tin cậy vì lệnh local có quyền của tài khoản worker.",
      },
      {
        title: "Khởi động run kiểm tra",
        body: "Trong **Giao việc**, chọn dự án vừa tạo, bấm **Tạo run**, đặt tên Baseline. Chọn **Chỉ acceptance checks**, **Mirror nội bộ** và 1 worker. Lưu, chọn đúng run rồi bấm **Start run**. Chờ nhãn **Đang chạy**. Nếu khởi động thất bại, xem kết quả kiểm tra trước khi chạy.",
      },
      {
        title: "Giao công việc",
        body: "Bấm **Tạo công việc**. Nhập tiêu đề “Kiểm tra README” và tiêu chí “Đọc được dòng đầu của README.md”. Lưu, mở thẻ vừa tạo rồi bấm **Kiểm tra baseline**. Có thể theo dõi lượt chạy trong Sessions.",
      },
      {
        title: "Xác nhận kết quả",
        body: "Mở thẻ trong **Cần duyệt** rồi chọn **Xem attempt** khi thấy **Chờ nghiệm thu**. Trong **Bằng chứng kiểm thử**, xác nhận PASS, bấm **Mở log** và đối chiếu dòng đầu với README.md. Repo mẫu sẽ in **Factory demo**. Nhập lý do có ít nhất 5 ký tự, bấm **Nghiệm thu revision**. Task phải chuyển sang **Đã nghiệm thu**. Bấm **Stop run** sau khi hoàn tất.",
        note: "Muốn agent sửa mã, tạo một run khác với runtime Theo vai trò. Run chỉ kiểm tra không gọi model.",
      },
    ],
  },
  {
    id: "setup",
    title: "Khởi động và đăng nhập",
    intro:
      "Nếu bạn đang đọc trang này trên Factory đã chạy, hãy kiểm tra worker và chuyển tới bài thử đầu tiên. Các lệnh dưới đây dành cho máy cài đặt.",
    terms:
      "cài đặt install login password API localhost sqlite port server uv dev.sh macOS Linux",
    next: "start",
    steps: [
      {
        title: "Kiểm tra môi trường",
        body: "Dùng macOS hoặc Linux với Python 3.11+, uv, Git 2.38+, Node.js 22.12+ và npm. Mở terminal tại thư mục gốc Agensh có thư mục factory. Chạy kiểm tra cục bộ không cần Docker hay tài khoản Codex.",
        example: {
          label: "Kiểm tra công cụ",
          code: "python3 --version\nuv --version\ngit --version\nnode --version\nnpm --version",
        },
      },
      {
        title: "Chạy Factory trên máy cá nhân",
        body: "Khi chưa có dịch vụ nào chạy trên thư mục dữ liệu này, dùng lệnh sau để cài phụ thuộc, build web, cập nhật cơ sở dữ liệu và mở API cùng worker. Khi nâng cấp bản cũ, hãy sao lưu trước.",
        example: { label: "Khởi động Factory", code: "bash factory/dev.sh" },
        note: "Giữ terminal mở. Lần đầu đặt mật khẩu từ 12 ký tự. Mở http://127.0.0.1:8787 rồi đăng nhập với tài khoản operator và mật khẩu vừa đặt. Ctrl+C để dừng. Đặt FACTORY_PORT nếu cần đổi cổng của dev.sh.",
      },
      {
        title: "Xác nhận API và worker",
        body: "Mở terminal thứ hai. Địa chỉ /readyz phải trả về ready bằng true. Sau khi đăng nhập, kiểm tra Worker trong Help. Worker ngoại tuyến vẫn cho phép lưu task nhưng chưa thể nhận việc.",
        example: {
          label: "Kiểm tra API local",
          code: "curl -fsS http://127.0.0.1:8787/readyz",
        },
      },
      {
        title: "Tùy chọn chạy từng dịch vụ riêng",
        body: "Chỉ dùng cách này thay cho dev.sh. Với thư mục dữ liệu mới, cần make. Chạy các bước sau một lần. Bỏ qua init nếu đã có tài khoản khởi tạo. Chỉ migrate khi API và worker đã dừng.",
        example: {
          label: "Cài mới và khởi tạo",
          code:
            "make -C factory setup web\n" + cli + " init\n" + cli + " migrate",
        },
      },
      {
        title: "Mở hai terminal",
        body: "Chạy dòng đầu ở terminal dành cho API, dòng sau ở terminal khác dành cho worker. Dùng chung thư mục làm việc, FACTORY_DATA, cấu hình DB và thư mục repo. Chỉ chạy một tiến trình worker cho mỗi Factory.",
        example: {
          label: "API và worker riêng",
          code: cli + " serve\n" + cli + " worker",
        },
        note: "Đã có tài khoản nhưng quên mật khẩu? Xem Quyền và vận hành. Với triển khai cho nhóm, làm theo docs/factory-operations.md trên máy chủ.",
      },
      {
        title: "Chuyển nhanh giữa các màn hình và công việc",
        body: "Chọn **Chuyển nhanh** hoặc nhấn **⌘K** hay **Ctrl+K** khi ở ngoài ô nhập và hộp thoại. Gõ tên màn hình có dấu hoặc không dấu. Từ hai ký tự, bạn cũng có thể tìm công việc trong dự án theo tiêu đề hoặc mã thẻ. Dùng ↑ ↓ để chọn, Enter để mở và Esc để quay lại.",
      },
      {
        title: "Dùng bảng Kanban",
        body: "Mở thẻ để xem tiêu chí và các thao tác. Dấu ✓ đếm lệnh đạt trên đúng commit, biểu tượng liên kết đếm phụ thuộc đã đáp ứng. Kéo trong cột hoặc nhấn Option/Alt + ↑ ↓ để sắp xếp cục bộ. Kéo sang cột khác chỉ mở thao tác phù hợp với quyền của bạn. Cần xác nhận trước khi giao việc hay nghiệm thu.",
        note: "Chọn Danh sách để xem theo hàng. Nút cạnh biểu tượng Factory thu gọn thanh bên. Ở cuối thanh điều hướng, chọn Giao diện để chuyển giữa Than chì, Sáng hoặc Theo hệ thống.",
      },
    ],
  },
  {
    id: "projects",
    title: "Kết nối repository",
    intro:
      "Mỗi dự án có một bản Git riêng gọi là mirror. Mỗi lượt thực thi dùng một clone riêng từ mirror. Factory lấy các commit đã lưu trên nhánh bạn chọn.",
    terms:
      "repo git clone import remote nguồn npm pytest unittest acceptance command argv tests",
    next: "agents",
    tools: ["git"],
    steps: [
      {
        title: "Chọn đúng đường dẫn và nhánh",
        body: "Quản trị viên Factory bấm **Kết nối dự án**. Dùng đường dẫn tuyệt đối dưới thư mục được phép trên máy chủ. Mặc định đó là thư mục cha của thư mục chạy Factory. Có thể đổi bằng FACTORY_REPOSITORY_ROOT khi khởi động cả hai dịch vụ. Chạy các lệnh sau trong repo nguồn để lấy đường dẫn, tên nhánh hiện tại và commit.",
        example: {
          label: "Xác nhận repo Git",
          code: "git rev-parse --show-toplevel\ngit branch --show-current\ngit log -1 --oneline",
        },
        note: "Chọn một nhánh có commit. Nếu dòng tên nhánh trống, hãy xác định nhánh đích trước. File chưa commit trong checkout nguồn sẽ không xuất hiện ở worker.",
      },
      {
        title: "Dùng nguồn đã đăng ký",
        body: "Với Compose, đặt repo ở $FACTORY_HOME/sources/ten-du-an và nhập **/sources/ten-du-an** trong giao diện. Với nguồn HTTPS, quản trị viên khai báo alias trong sources.json dưới FACTORY_DATA. Chọn alias ở **Nguồn đã đăng ký**. Hướng dẫn tệp quyền đọc nằm trong factory/README.md.",
        note: "Chỉ đặt thông tin xác thực Git trong tệp bí mật trên host. Không dán token vào URL, task, prompt hay lệnh kiểm tra.",
      },
      {
        title: "Đặt lệnh nghiệm thu",
        body: "Mỗi lệnh là một mảng chuỗi gồm tên chương trình và từng đối số. Dùng từ 1 đến 20 lệnh, chạy từ gốc clone. Tách các lệnh thành nhiều mảng, tránh ghép bằng toán tử shell. Ví dụ Python dưới đây cần thư mục tests chứa bài thử unittest.",
        example: {
          label: "JSON cho Python unittest",
          code: '[["python3","-m","unittest","discover","-s","tests"]]',
        },
      },
      {
        title: "Kiểm tra phụ thuộc của repo",
        body: 'Mỗi clone mới cần môi trường riêng. Chủ dự án mở **Cấu hình → Lệnh chuẩn bị (JSON argv)**. Với Node có package-lock.json, dùng ví dụ bên dưới để cài phụ thuộc. Trong Acceptance commands nhập riêng [["npm","test"]]. Để [] nếu không cần chuẩn bị.',
        example: {
          label: "JSON cho Node.js local",
          code: '[["npm","ci","--ignore-scripts","--no-fund","--no-audit"]]',
        },
        note: "Xem **Gợi ý từ lockfile** sau khi kết nối, kiểm tra từng lệnh rồi mới lưu. Chỉ dùng repo tin cậy. Lệnh chạy bằng quyền worker, chỉ được tạo tệp Git bỏ qua. Nếu chuẩn bị lỗi, Factory dừng trước khi gọi agent. Planner và CI cho PR bỏ qua lệnh chuẩn bị cục bộ.",
      },
      {
        title: "Chọn cách bàn giao",
        body: "Chỉ bật **Bắt buộc PR Gitea hoặc GitHub** khi đã có Docker, image CI và người duyệt độc lập. Tùy chọn này áp dụng cả khi đồng bộ. Sau khi kết nối, chọn dự án ở đầu trang. Chủ dự án có thể thay lệnh trong **Cấu hình** khi không còn lượt chờ, đang chạy, đang review hoặc chưa rõ trạng thái. Tạo run mới để dùng lệnh mới.",
      },
      {
        title: "Đánh giá lệnh trước khi lưu",
        body: "Chủ dự án mở cấu hình nghiệm thu, nhập mảng argv rồi chọn **Đánh giá lệnh**. Dùng ít nhất một bộ test hành vi chạy được trên repo. Chỉ kiểm tra cú pháp, build hoặc so toàn bộ cây với một commit cũ có thể bỏ sót lỗi hoặc chặn mọi thay đổi hợp lệ.",
        note: "Khi lệnh thay đổi, tạo run mới để dùng cấu hình mới. Run cũ giữ bộ lệnh đã chốt. Kết quả phân tích tĩnh không chứng minh độ bao phủ.",
      },
      {
        title: "Đọc kết quả đường dẫn theo số thứ tự lệnh",
        body: "Factory đếm đường dẫn nhận diện được trong cây Git của mirror. Trong **Xem attempt → Thay đổi code**, mở **Phạm vi kiểm thử** để đọc cảnh báo. Factory chỉ đối chiếu đường dẫn của các lệnh đã ghi nhận trên đúng commit của lượt đó. Nếu thấy **thiếu**, kiểm tra tên tệp, thư mục làm việc và bước chuẩn bị. Giá trị **chưa xác minh** có thể do mẫu động, liên kết tượng trưng hoặc giới hạn đọc.",
        note: "Nếu lệnh pytest chọn từng tệp và bỏ sót test mới trong cùng module, hãy bổ sung tệp đó hoặc chọn cả thư mục test phù hợp. Chạy baseline để xác nhận.",
      },
      {
        title: "Kiểm tra phạm vi công việc",
        body: "Trong **Giao việc lớn**, mô tả tiêu chí cùng đường dẫn tương đối như services/dashboard/src/App.tsx. Chọn **Kiểm tra phạm vi**. Nếu lệnh chỉ chạy cho module khác, bổ sung kiểm thử đúng phần cần sửa và tạo run mới. Sau khi agent hoàn thành, mở diff trong Attempt để kiểm tra những tệp thực sự thay đổi.",
      },
      {
        title: "Ưu tiên lệnh liên quan với Affected CI",
        body: "Trong **Cấu hình**, bật **Affected CI cho Agensh** và tạo run mới. Khi đã có commit, mở **Xem attempt → Tóm tắt** để xem nhóm thay đổi, SHA và thứ tự chạy. Lệnh cục bộ mà Factory nhận diện được có thể chạy trước. Các kết quả sớm chỉ giúp tìm lỗi.",
        note: "Mọi lệnh nghiệm thu vẫn phải đạt. Trên PR, Factory giữ nguyên bộ kiểm tra Docker trên cả base và head.",
      },
    ],
  },
  {
    id: "agents",
    title: "Agent và model",
    intro:
      "Agensh ACP và Codex exec dùng Codex theo hồ sơ vai trò. Antigravity dùng profile và model của từng Project Run.",
    terms:
      "agent chính phụ main helper reviewer model registry routing fallback dự phòng login profile override agy mgy Antigravity multigravity quota nhiều tài khoản",
    tools: ["agents"],
    next: "runs",
    steps: [
      {
        title: "Kiểm tra Antigravity và các tài khoản mgy",
        body: "Trên máy chạy worker, dùng đúng tài khoản hệ điều hành của worker để kiểm tra các lệnh bên dưới. Thay ten-profile bằng tên đã có trong danh sách. Đăng nhập trước bằng mgy ten-profile nếu cần. Khi chỉ dùng agy, đăng nhập bằng agy login.",
        example: {
          label: "Kiểm tra Antigravity CLI và profile mgy",
          code: "agy --version\nmgy list\nmgy ten-profile models\nmgy ten-profile usage",
        },
        note: "Quản trị viên mở **Agents & Models → Antigravity** để xem từng profile, model và phần trăm hạn mức còn lại. Worker cập nhật khoảng 3 phút một lần. Hạn mức của tài khoản gồm cả hoạt động ngoài Factory.",
      },
      {
        title: "Chạy song song với hai tài khoản",
        body: "Trong **Giao việc → Tạo run**, chọn **Antigravity · agy / mgy**, chọn profile và model, sau đó bấm **Tạo run**. Bấm **Start run** và giao task vào run đã chọn. Lặp lại với profile khác cho task độc lập. Hai lượt chạy cùng lúc cần ít nhất hai slot trống và các giới hạn dự án, vai trò cho phép.",
        note: "Chỉ quản trị viên Factory chọn tài khoản khi tạo run. Operator có thể giao task vào run đã cấu hình. Mọi vai trò dùng chung model của run. Bỏ model và reasoning Codex đặt riêng trên task trước khi giao. Factory không tự đổi tài khoản khi gặp lỗi hoặc hết hạn mức.",
      },
      {
        title: "Cài Codex CLI nếu cần",
        body: "Chạy trên máy worker bằng tài khoản hệ điều hành chạy dịch vụ. Lệnh chỉ cài khi chưa tìm thấy codex trong PATH, dùng phiên bản của factory/deploy/Dockerfile. Nếu đã dùng Compose, CLI có sẵn trong worker.",
        example: {
          label: "Kiểm tra hoặc cài Codex trên máy cá nhân",
          code: "command -v codex >/dev/null || npm install --global --ignore-scripts --no-fund --no-audit @openai/codex@0.180.0\ncodex --version",
        },
        note: "Nếu worker chạy với PATH khác, đặt FACTORY_CODEX_BINARY trỏ tới tệp thực thi khi khởi động dịch vụ.",
      },
      {
        title: "Xác nhận Codex trên worker",
        body: "Đăng nhập dưới tài khoản chạy worker. Nếu đã đăng nhập, chỉ cần kiểm tra trạng thái bằng dòng thứ hai. Chờ khoảng một phút để worker cập nhật **Model Registry**. Với Compose dùng factory/deploy/stack.sh login trên host.",
        example: {
          label: "Đăng nhập Codex trên máy worker",
          code: "codex login\ncodex login status",
        },
        note: "Registry liệt kê những model worker nhìn thấy. Hạn mức tài khoản và khả năng thực thi vẫn phụ thuộc vào nhà cung cấp.",
      },
      {
        title: "Đặt mặc định và ngoại lệ theo repo",
        body: "Trong **Hồ sơ agent**, quản trị viên chọn **Toàn Factory** để đặt mặc định. Chủ dự án chọn **Dự án** để ghi đè. Bấm **Cấu hình** ở Main Agent hoặc Helper, chọn model, reasoning được hỗ trợ, quyền và runtime, rồi **Lưu hồ sơ**. Để trống trường muốn kế thừa.",
        note: "Mỗi trường được xét theo thứ tự task → run → vai trò dự án → mọi vai trò dự án → vai trò Factory → mọi vai trò Factory → worker.",
      },
      {
        title: "Dùng hai model trong cùng run",
        body: "Chọn **Theo vai trò** và để model cùng reasoning của run ở **Kế thừa**. Tạo một task cho Main và một task cho Helper. Mỗi task có clone và session riêng. Main không tự mở agent phụ. Muốn chạy song song, chọn 2 worker khi host và dự án đủ slot. Nếu Helper cần kết quả của Main, đặt phụ thuộc và nghiệm thu Main trước.",
      },
      {
        title: "Tối ưu token cho công việc trong repo",
        body: "Vào **Agents & Models → Hồ sơ agent → Dự án**, bấm **Cấu hình** ở Helper rồi tìm **Tối ưu token**. Với việc chỉ cần file và test cục bộ, thử **Tắt Apps, plugin và tìm kiếm web**. Để tắt tùy chọn này nếu cần tích hợp. Máy chủ MCP cấu hình riêng vẫn theo thiết lập worker. Dùng **Đọc code theo phạm vi** khi mô tả có đường dẫn từ gốc repo và tên hàm. Agent nhận gợi ý vị trí từ commit gốc và có thể mở rộng khi cần.",
        note: "Các tùy chọn mới mặc định tắt. Để trống để kế thừa. Số 0 ở **Token mỗi kết quả công cụ** dùng mặc định Codex. Chỉ thử giới hạn 512–100.000 khi output dài. Mức quá thấp cắt cả log test và diff, khiến agent phải đọc thêm. Đây là giới hạn cho từng kết quả trong lịch sử.",
      },
      {
        title: "Kiểm tra mã gốc và theo dõi phiên",
        body: "Bật **Kiểm tra trước khi gọi model** nếu lệnh nghiệm thu chạy được trên commit gốc. Khi kiểm tra lỗi, lượt dừng trước khi gọi model. Xem lỗi và sửa môi trường hoặc lệnh. Nếu task phải sửa test đang đỏ hoặc tạo file mà lệnh yêu cầu, hãy tắt kiểm tra trước. Factory vẫn kiểm tra kết quả sau khi sửa.",
        note: "Hồ sơ Codex mới bật **Cảnh báo lệnh lặp** theo mặc định. Cùng một lệnh hoặc một chuỗi 2–4 lệnh cho cùng kết quả 3 lần sẽ tạo cảnh báo. Bật thêm **Cảnh báo chưa có chỉnh sửa** nếu muốn biết khi agent có quyền sửa đã chạy 12 lệnh mà chưa thấy sự kiện sửa file. Mở **Token burn** để xem chi tiết. Cảnh báo không tự hủy phiên.",
      },
      {
        title: "Chọn vai trò tự động",
        body: "Trong **Quy tắc định tuyến**, đặt điều kiện loại việc hoặc độ phức tạp. Ví dụ, gán việc Review đơn giản cho Helper. Khi task chọn Tự động, quy tắc khớp đầu tiên ở dự án được ưu tiên, sau đó đến Factory, cuối cùng là Main Agent. Vai trò chọn trực tiếp trên task luôn được ưu tiên.",
      },
      {
        title: "Đặt quyền, giới hạn và model dự phòng",
        body: "Dùng **Chỉ đọc** để khảo sát trong run nội bộ. Dùng **Đọc và sửa** khi cần tạo thay đổi hoặc PR. Đặt thời gian chờ, token mỗi lượt và số lượt song song của vai trò trong dự án. Chọn model dự phòng hỗ trợ cùng mức reasoning.",
        note: "Dự phòng chỉ áp dụng trước khi giao nếu model chính bị khóa hoặc vắng trong danh sách còn hạn. Một lượt đã giao giữ nguyên hồ sơ. Nếu gặp lỗi quota khi agent đã bắt đầu làm việc, kiểm tra kết quả trước khi thử lại. Factory không tự chạy lại lượt có thể đã thay đổi dữ liệu.",
      },
      {
        title: "Chọn run theo quỹ token",
        body: "Chủ dự án vào **Quỹ token → Tạo quỹ**. Đặt trần mềm, mức giữ chỗ và số slot. Thêm các run đã cấu hình, sắp thứ tự ưu tiên rồi giới hạn theo vai trò, loại việc và độ phức tạp nếu cần. Trong **Giao việc**, chọn **Chọn run theo quỹ** trên một task độc lập.",
        note: "Đối chiếu quyền, model, quy trình, đích bàn giao, số token và lý do loại từng run trước khi xác nhận. Nếu dữ liệu hết hạn, kiểm tra lại. Lượt đã cấp không tự chuyển sang tài khoản khác.",
      },
      {
        title: "Xác minh bài học trước khi dùng lại",
        body: "Từ lượt cuối đã nghiệm thu, chủ dự án chọn **Ghi lại bài học từ lượt đã nghiệm thu**, chọn lệnh và mô tả kết quả đã thấy. Vào **Bài học → Xem nguồn** để kiểm chứng rồi chọn **Xác minh → Cho phép dùng lại**. Mở số lượt nhận để đối chiếu kết quả. Chọn **Lưu trữ** để ngừng cấp gợi ý.",
        note: "Chỉ ghi thông tin có thể gửi tới model. Lượt viết mã mới có thể nhận tối đa ba bài học phù hợp trong cùng dự án. Bài học không thay thế kiểm tra, Tester hay quyền duyệt.",
      },
    ],
  },
  {
    id: "runs",
    title: "Giao việc cho agent",
    intro:
      "Một run gom nhiều task của cùng dự án và giữ các lệnh nghiệm thu tại lúc tạo. Một attempt là một lượt thực thi của một task. Lượt gọi model dùng hạn mức thật.",
    terms:
      "task run dispatch start preflight deadline timeout stop pause resume cancel dependency worker việc lớn planner chia nhỏ kế hoạch hỏi đáp chuông thông báo trình duyệt tự giao song song",
    tools: ["tasks", "sessions"],
    next: "sessions",
    steps: [
      {
        title: "Chuẩn bị kiểm tra cho task sửa mã",
        body: "Dùng bộ kiểm thử của dự án. Nếu tiếp tục trên repo **Factory demo** sau bài thử đầu tiên, hãy dừng run Baseline. Trong **Cấu hình**, thay lệnh nghiệm thu của dự án demo bằng JSON dưới đây và bấm **Lưu cấu hình** trước khi tạo run mới. Chọn hồ sơ cho phép **Đọc và sửa**.",
        example: {
          label: "JSON cho task thêm USAGE.md trên repo mẫu",
          code: JSON.stringify([
            [
              "python3",
              "-c",
              "raise SystemExit(0 if open('README.md', encoding='utf-8').read().strip() == 'Factory demo' and 'python3' in open('USAGE.md', encoding='utf-8').read() else 'Kiểm tra README.md và USAGE.md')",
            ],
          ]),
        },
        note: "Chỉ dùng ví dụ này trên mirror nội bộ của repo mẫu. Lệnh cần USAGE.md ở bản sau khi sửa. CI của PR kiểm tra cả bản gốc nên sẽ thất bại nếu tệp chưa tồn tại.",
      },
      {
        title: "Chọn đúng dự án và runtime",
        body: "Trong **Giao việc**, bấm **Tạo run**. Chọn **Theo vai trò** để dùng runtime từ hồ sơ, mặc định là Agensh ACP. Để chạy bằng một tài khoản mgy, chọn **Antigravity** rồi chọn profile và model. Agensh ACP và Codex exec dùng Codex. Chỉ acceptance checks không gọi model. Để thử trên repo mẫu, chọn **Mirror nội bộ**, 1 worker và thời hạn đủ cho cả agent lẫn kiểm thử.",
      },
      {
        title: "Chọn quy trình và số lần nghiệm thu",
        body: "Trong **Tạo run → Quy trình**, chọn **Tester độc lập · Một lần duyệt cuối** cho việc lớn. Sau khi bạn duyệt kế hoạch, Factory làm lần lượt trên các nhánh riêng. Mỗi bước đạt được ghép tạm và cấp cho bước kế. Chủ dự án chỉ cần nghiệm thu một lần trên bản tổng hợp. Với PR, chủ dự án khác người giao việc duyệt PR cuối.",
        note: "Muốn chạy đồng thời và duyệt bản ghép, chọn **Song song · Tester độc lập · Một lần duyệt cuối** và cấp ít nhất hai worker. Muốn duyệt riêng từng đầu việc, chọn **Tester độc lập · Duyệt từng việc** hoặc **Tester theo rủi ro**. Khi duyệt từng việc, bước phụ thuộc chờ các việc liên quan được nghiệm thu. Chế độ **Không thêm Tester** vẫn chạy kiểm thử và giữ duyệt cuối của từng task.",
      },
      {
        title: "Khi bước kiểm tra cuối chỉ có quyền đọc",
        body: "Với mirror nội bộ và quy trình duyệt bản ghép cuối, hãy xem mục **Cho phép Developer sửa lỗi tích hợp** khi duyệt kế hoạch. Tùy chọn này xuất hiện khi bước cuối do Tester hoặc Reviewer chỉ đọc thực hiện và có nhánh đầu vào của Developer được phép sửa. Bỏ chọn nếu bạn muốn Factory hỏi trước khi chuyển lỗi.",
        note: "Nếu Tester độc lập báo lỗi, Factory giao đúng bản ghép cho Developer của nhánh đã qua kiểm thử. Tester giữ quyền đọc. Sau tối đa hai lượt tự sửa, Factory sẽ hỏi nếu còn lỗi. Bản sửa phải qua kiểm thử và một phiên Tester mới trước khi bạn nghiệm thu.",
      },
      {
        title: "Tester kiểm tra gì và tốn bao nhiêu lượt",
        body: "Sau khi các lệnh kiểm tra đạt, Factory giao đúng commit cho một phiên Tester mới chỉ đọc. Tester đối chiếu yêu cầu, xem code và thực hiện kiểm tra độc lập. Factory chạy lại lệnh nghiệm thu trước khi chuyển sang duyệt. Một việc đạt ngay thường dùng hai phiên. Việc lớn có thêm Planner. Mỗi phiên dùng ngân sách chung.",
        note: "Chế độ theo rủi ro chỉ bỏ qua phiên Tester cho một số báo cáo chỉ đọc và bản sửa tài liệu nhỏ. Mã nguồn, việc phức tạp hoặc ưu tiên cao vẫn cần Tester. Muốn đặt model riêng cho Tester, chọn hồ sơ Tester trong **Agents & Models** và để run Codex kế thừa model.",
      },
      {
        title: "Tester thiếu bằng chứng hoặc cần kiểm tra lại",
        body: "Khi Tester chỉ đọc không tạo được tệp tạm, hãy xem **Bằng chứng kiểm thử** của Runner. Với mirror nội bộ, nếu Tester yêu cầu thêm bằng chứng, Runner có thể chạy lại bộ lệnh đã duyệt trên đúng commit và gửi kết quả đạt cho một phiên Tester mới. Lượt này tốn token nhưng không tính là lượt sửa mã. Với PR, hãy kiểm tra CI khi Factory hỏi.",
        note: "Nếu Tester báo lỗi và đang chờ chỉ dẫn, ghi rõ bằng chứng mới và chọn **Chỉ yêu cầu Tester kiểm tra lại cùng commit**. Factory giữ báo cáo cũ, chỉ giao phiên đọc và hỏi lại nếu còn lỗi. Kết quả vẫn cần duyệt cuối.",
      },
      {
        title: "Đặt thời gian chạy",
        body: "Để trống Timeout và Thời hạn run để xem gợi ý theo lịch sử dự án. Factory lấy thời gian dài nhất trong tối đa 30 lượt đã có kết quả, cộng 50% và 2 phút, tối thiểu 30 phút mỗi tiến trình. Thời hạn tự tính tối thiểu 6 giờ. Với kế hoạch dài hoặc cần chờ duyệt, nhập thời hạn phù hợp trước khi tạo run.",
      },
      {
        title: "Kiểm tra và bắt đầu",
        body: "Chọn tên run trong **Project Run**, bấm **Kiểm tra trước khi chạy**, đọc kết quả rồi bấm **Start run** khi run sẵn sàng. Start cũng kiểm tra môi trường. Chờ **Đang chạy**. Run chưa Start có thể nhận task vào hàng đợi.",
      },
      {
        title: "Giao một mục tiêu lớn",
        body: "Chọn **Giao việc lớn**. Viết mục tiêu, hành vi cần giữ và các ràng buộc. Chọn run dùng agent hoặc **Tạo run mới**. Bấm **Phân tích repo**. Nếu run còn là bản nháp, bấm **Xếp hàng phân tích** rồi **Start run**. Planner đọc bản sao từ mirror, tìm tệp liên quan và đề xuất từ 1 đến 20 việc.",
        example: {
          label: "Ví dụ cho repo bán hàng đã có giỏ hàng",
          code: "Thêm phí giao hàng vào tổng tiền theo quy ước của repo. Giữ nguyên cách làm tròn và hóa đơn cũ. Bổ sung kiểm thử. Hỏi tôi nếu còn thiếu quy tắc tính phí.",
        },
        note: "Hãy đồng bộ commit nguồn cần phân tích vào mirror trước. Phân tích chỉ đọc và dùng token. Kiểm tra thời hạn của run vì đồng hồ vẫn chạy khi chờ duyệt hoặc trả lời.",
      },
      {
        title: "Trả lời khi agent cần quyết định",
        body: "Bấm chuông để đến đúng câu hỏi ở task giao trực tiếp, Planner, Tester hoặc bước đang làm. Chuông và tiêu đề tab đếm câu hỏi bạn có quyền trả lời trên mọi dự án. **Trả lời và tiếp tục** ghi quyết định và mở một lượt mới. Không gửi thông tin đăng nhập.",
        note: "Trong lúc chờ, agent trả slot. Lượt mới nhận quyết định, không nhận tệp dở dang chưa kiểm tra. Khi Planner hoặc Tester gửi sai định dạng, Factory thử lại một lần trước khi hỏi. Run đã dừng cần giao lại trên run mới.",
      },
      {
        title: "Tự sửa khi kiểm tra trượt",
        body: "Mỗi vòng giao việc có tối đa hai lượt tự sửa, tính chung lỗi kiểm thử và vấn đề Tester tìm thấy. Lượt sửa bắt đầu từ commit có lỗi, dùng lại hồ sơ lập trình viên và chạy lại kiểm thử. Với PR Gitea có Tester, Factory kiểm tra nhánh gốc trước phiên lập trình. PR của bản trượt được đóng nếu đã tạo và đủ điều kiện tự sửa.",
        note: "Nếu cả hai lượt sửa vẫn trượt, mở chuông để xem lỗi đã lọc và trả lời. Lượt theo chỉ dẫn bắt đầu trên đúng SHA đã ghim. Khóa model toàn Factory chặn cả lượt tự sửa và lượt theo câu trả lời. Khi nền hoặc bộ kiểm tra đã đổi, đóng câu hỏi để giao lại. Factory dùng luồng lỗi thông thường cho lỗi gọi model, hạ tầng, timeout, baseline, lệnh chỉ kiểm tra, hủy hoặc kết quả chưa rõ.",
      },
      {
        title: "Nhận thông báo khi Factory ở nền",
        body: "Mở chuông và bật **Thông báo trình duyệt trên máy này**, rồi cho phép khi trình duyệt hỏi. Giữ một tab Factory đang mở để nhận thông báo. Thông báo hệ thống chỉ nhắc bạn mở Factory và có thể bấm để xem đúng câu hỏi. Bạn có thể tắt bằng cùng tùy chọn.",
        note: "Chuông và thông báo trong Factory vẫn hoạt động nếu bạn từ chối quyền hoặc trình duyệt không hỗ trợ. Nếu đã chặn quyền, có thể đổi trong cài đặt của trang.",
      },
      {
        title: "Duyệt một lần để tự giao việc",
        body: "Đọc nhận xét về repo, phạm vi, tiêu chí và thứ tự. Dùng **Chỉnh sửa** để thêm hoặc bỏ bước, đổi vai trò và chọn việc cần chờ. Bấm **Duyệt và tự giao**. Trong chế độ duyệt cuối, **Đã ghép tạm** có nghĩa là bước tiếp theo dùng được code đó. Chỉ khi chủ dự án duyệt bản tổng hợp thì tiến độ mới cộng các bước đã hoàn thành.",
        note: "Trong kế hoạch, xem số lượt và token, bao gồm phần input từ cache. Mở từng lượt để xem log, diff và bằng chứng. Nếu nhánh gốc thay đổi trước khi duyệt bản tổng hợp, phân tích lại mục tiêu trên phiên bản mới.",
      },
      {
        title: "Khi hai nhánh song song có cùng bản gốc",
        body: "Khi duyệt từng việc trên mirror nội bộ, sau khi nghiệm thu nhánh đầu, mở lại kế hoạch. Nếu nhánh thứ hai đã cũ, chủ dự án chọn **Kiểm tra lại trên nền mới**. Factory ghép trong bản sao riêng và chạy lại kiểm thử. Run có Tester sẽ dùng thêm phiên Tester sau khi ghép thành công. Kiểm tra diff và nghiệm thu commit mới. Nếu có xung đột, xem **Conflicts**.",
      },
      {
        title: "Viết yêu cầu có thể kiểm tra",
        body: "Chọn **Tạo công việc**. Ghi rõ tệp cần sửa, đầu ra mong đợi, những gì cần giữ nguyên và cách kiểm chứng. Chọn ưu tiên, vai trò, loại việc và độ phức tạp. Nếu thêm phụ thuộc, chỉ giao sau khi task trước đã nghiệm thu.",
        example: {
          label: "Yêu cầu mẫu trên repo demo",
          code: "Thêm USAGE.md với một lệnh dùng python3 đọc dòng đầu của README.md từ thư mục gốc repo. Giữ nguyên README.md và mọi tệp khác.",
        },
        note: "Ví dụ tiêu chí nghiệm thu cho task trên là “Chỉ thêm USAGE.md. Lệnh trong tài liệu in ra Factory demo”. JSON mẫu kiểm tra nội dung README và sự xuất hiện của python3 trong USAGE.md. Người duyệt cần xem diff, đọc kỹ lệnh và thử lệnh an toàn trong môi trường tách biệt.",
      },
      {
        title: "Đối chiếu trước khi giao",
        body: "Sau khi **Lưu công việc**, mở thẻ để kiểm tra model, vai trò và runtime trong mục **Dự kiến**. Bấm **Giao vào run** đúng một lần. Để giao Codex exec ngoài run cho dự án local, chọn **Tất cả · giao trực tiếp**, xem tùy chọn **Thêm Tester · Dùng token** rồi bấm **Giao Codex**. Nhập mã ngắn, tiêu đề hoặc tên hiển thị của việc đồng bộ vào ô tìm và nhấn Enter để tìm trên mọi trang.",
      },
      {
        title: "Tạm dừng hoặc kết thúc",
        body: "**Pause run** ngừng cấp việc mới cho run và cho lượt đang chạy thời gian kết thúc. Quá thời gian chờ, worker yêu cầu hủy. **Resume run** tiếp tục khi điều kiện cho phép. Thời hạn run vẫn tính cả lúc tạm dừng. **Stop run** kết thúc run, hãy đợi bàn giao xong rồi mới dừng.",
        note: "Tạm dừng cấp việc trên đầu trang là thao tác toàn Factory, giữ nguyên các lượt đang chạy. Muốn hủy riêng, mở chi tiết lượt trong Sessions.",
      },
      {
        title: "Tiếp tục sau khi máy ngủ hoặc run hết giờ",
        body: "Nếu một lượt có trạng thái **Chưa rõ**, quản trị viên phải kiểm tra tiến trình và đối soát trước. Với run nội bộ dừng vì hết thời hạn, chủ dự án chọn **Gia hạn run** để kiểm tra lại môi trường và cấp thêm đúng khoảng thời gian ban đầu. Ngân sách và kết quả Tester được giữ nguyên. Các bước đủ điều kiện trong kế hoạch đã duyệt có thể tự chạy tiếp.",
        note: "Ở lượt bị gián đoạn, mở **Xem attempt** rồi thử lại. Factory dùng lại báo cáo Tester hoặc lần kiểm tra lỗi trên đúng commit khi còn hợp lệ. Nếu yêu cầu đã đổi, hãy xem lại phạm vi trước khi chọn làm lại từ nhánh gốc. Không thể gia hạn run có PR hoặc run đã dừng thủ công.",
      },
      {
        title: "Chạy song song và chỉ nghiệm thu một lần",
        body: "Tạo run với **Song song · Tester độc lập · Một lần duyệt cuối**. Chọn ít nhất 2 worker nếu máy còn chỗ. Kiểm tra cả số slot của host, dự án và vai trò. Trong **Giao việc lớn**, mô tả mục tiêu, yêu cầu Planner tự đọc repo và nêu tiêu chí. Duyệt đúng phụ thuộc một lần.",
        note: "Ví dụ hai bước xử lý API và UI độc lập có thể chạy cùng lúc. Bước tích hợp chờ cả hai qua Tester. Nếu có nhiều nhánh kết thúc riêng, Factory hiển thị thêm bước tích hợp và tính cả chi phí của Developer và Tester trước khi duyệt. Mirror chỉ đổi sau khi chủ dự án nghiệm thu bản ghép.",
      },
      {
        title: "Tìm bản ghép còn chờ duyệt khi run đã dừng",
        body: "Trong **Giao việc → Việc lớn**, mở kế hoạch có nhãn **Chờ duyệt cuối** và chọn **Xem bản ghép cuối**. Với mirror nội bộ, chủ dự án vẫn có thể kiểm tra diff và nghiệm thu đúng commit khi run đã dừng. Thao tác này không gọi lại agent.",
        note: "Với PR, giữ run hoạt động hoặc tạm dừng cho đến khi chủ dự án độc lập duyệt và PR được tích hợp.",
      },
      {
        title: "Dự báo token trước khi duyệt",
        body: "Xem **Dự báo token** khi chọn run, rồi xem lại sau khi Planner đề xuất hoặc bạn đổi số bước. Khi duyệt, số token cần thêm bao gồm các bước thực thi. Tổng dự kiến cộng phần Planner đã sử dụng đúng một lần. Nếu mới có ít mẫu, hãy xem mức tham khảo theo bước và kiểm tra lại khi có kết quả.",
      },
      {
        title: "Tự phục hồi khi worker hoặc model gián đoạn",
        body: "Tùy chọn **Tự phục hồi** bật sẵn khi tạo run trên giao diện. Lúc khởi động, Factory thử lại kết nối công cụ sau 15 và 60 giây. Khi chưa giao lệnh, Factory giữ hàng đợi nếu công cụ mất kết nối, model đã chọn biến mất hoặc nhà cung cấp báo hết quota. Xem lý do trong **Sessions**. Chờ xác nhận mới, kể cả khi đã qua giờ reset dự kiến.",
        note: "Nếu worker gián đoạn, run nội bộ chỉ tự giao lại tối đa 2 lần khi có đủ bằng chứng worker chưa nhận lệnh. Lượt có khả năng đã chạy sẽ cần đối soát. Đồng bộ Git và lệnh giao việc qua PR không tự giao lại. Không chuyển tài khoản mgy hay model giữa chừng. Thời hạn run và ngân sách vẫn áp dụng.",
      },
    ],
  },
  {
    id: "sessions",
    title: "Sessions và token",
    intro:
      "Dùng Sessions để xem ai đang chạy và vì sao phải chờ. Dùng Token burn để xem mức tiêu thụ đã ghi nhận.",
    terms:
      "ngân sách budget reservation slots worker usage cache reasoning token burn giá tiền cost",
    tools: ["sessions", "usage"],
    next: "review",
    steps: [
      {
        title: "Đọc đúng phạm vi",
        body: "Chọn dự án và run trước khi so sánh. Slot là vị trí chạy đồng thời, session là phiên làm việc của agent, turn là một lượt trao đổi trong phiên. Mở **Chi tiết** để xem lệnh, generation, heartbeat, check, model đã giao và model ghi nhận. Kết nối lại giao diện không tạo session mới.",
        note: "Hai phiên chạy cùng lúc có thể trùng phần đầu của mã. Nhãn **Native** hiển thị cả đầu và đuôi mã dài. Nếu vẫn trùng trong lịch sử đã tải, Factory hiện mã đầy đủ. Bấm mã lượt chạy để xem **Native session** trong chi tiết.",
      },
      {
        title: "Xác định chỗ nghẽn",
        body: "Kiểm tra hàng đợi và lý do chờ. Số worker của run còn chịu giới hạn toàn máy, dự án và hồ sơ vai trò. Hai run cùng repo chia sẻ giới hạn của cùng vai trò. Khi mất heartbeat, xem thời điểm cập nhật cuối trước khi kết luận một slot trống.",
      },
      {
        title: "Đọc mức tiêu thụ",
        body: "Trong **Token burn**, chọn khoảng thời gian, dự án, run hoặc attempt cần xem. Tổng ngân sách dùng input cộng output. Cache đã nằm trong input, reasoning có thể nằm trong output. Final evaluation được tính riêng. Không cộng lại các số này.",
        note: "Thiếu telemetry khác với dùng 0 token. Factory tính phần đọc cache vào input Antigravity đúng một lần. Codex exec có thể trả token nhưng thiếu tên model. Chỉ ước tính chi phí khi có dữ liệu và đơn giá được công bố bằng factory add-price.",
      },
      {
        title: "So sánh hiệu quả giữa các lần chạy",
        body: "Trong **Hiệu quả sử dụng token**, xem input chưa cache, tỷ lệ cache và credit Standard ước tính cho GPT-6.3 Astra hoặc GPT-6.2 Sol có số liệu phù hợp. Xem độ phủ trước khi so sánh. Mở **Cách tính và credit theo model** để xem từng model. Dấu gạch ngang nghĩa là chưa đủ dữ liệu. Đơn giá tiền tệ được quản lý riêng.",
        note: "Mỗi task đã duyệt chịu cả phần token của các lượt lỗi, hủy và thử lại trong bộ lọc. Các nhóm này có thể trùng nhau. Bỏ bộ lọc run và lượt để xem tối đa 5 dự án có quyền xem tiêu thụ nhiều nhất. Khi có đủ dữ liệu, Factory cảnh báo nếu tốc độ hiện tại có thể chạm trần trong 5 phút tới. Dự báo chưa tính phần giữ chỗ.",
      },
      {
        title: "Đặt ngân sách",
        body: "Quản trị viên đặt hạn mức toàn Factory ở **Cấu hình**. Chủ dự án đặt giới hạn dự án ở **Token burn**. Khi tạo run, đặt **Soft token cap**, mức giữ chỗ và cách xử lý hết hạn mức. Giới hạn riêng mỗi lượt nằm trong hồ sơ agent. Số 0 bỏ giới hạn ở cấp đó. Các cấp khác vẫn áp dụng.",
      },
      {
        title: "Khi không còn đủ token",
        body: "Xem lý do tạm dừng bên dưới **Project Run**. Trong **Token burn**, so sánh phần đã dùng và phần đang giữ chỗ của từng cấp. Mỗi lượt gọi model giữ mức lớn hơn giữa dự án và run. Nếu chỉ thiếu chỗ tạm thời, có thể chờ lượt khác kết thúc.",
        note: "Ngưỡng token là ngưỡng mềm. Khi dữ liệu đến trễ hoặc trong lúc chờ dừng, tổng thực tế có thể vượt mức đặt.",
      },
      {
        title: "Gỡ trần của run đang tạm dừng",
        body: "Đợi trạng thái **Đã pause**. Chủ dự án chọn **Tăng ngân sách run**, nhập mức mới hoặc đánh dấu **Bỏ hạn mức token của run**. Ghi lý do và xác nhận. Số đã dùng vẫn được giữ. Kiểm tra thời hạn, hạn mức dự án, Factory và hồ sơ agent trước khi chọn **Resume run**.",
        note: "Resume cho phép cấp việc tiếp từ hàng đợi. Nếu một lượt đã bị hủy sau thời gian chờ, kiểm tra phần việc còn lại rồi giao lại task. Run đã dừng hẳn cần tạo mới.",
      },
      {
        title: "Phân biệt việc chờ và việc bị chặn",
        body: "**Backlog** có thể đang chờ bước trước qua Tester hoặc chờ nghiệm thu. **Đã giao** có thể đang chờ slot, model hoặc hạn mức. Xem lý do trong **Sessions** và mở Attempt để xem lượt trước. Khi gặp **unknown**, xác minh tiến trình cũ đã dừng trước khi đối soát, kể cả khi thấy slot trống trên máy.",
      },
      {
        title: "Đo mức tự chủ",
        body: "Trong **Tiến độ → Mức tự chủ của Factory**, một kế hoạch tính một mục tiêu. Việc có agent giao riêng cũng tính một mục tiêu. Tỷ lệ tự đến bước duyệt lấy số mục tiêu đã đến bước duyệt cuối mà không hỏi hay cần hỗ trợ, chia cho tổng số đã nghiệm thu, chờ duyệt cuối và bị chặn. Xem thêm tỷ lệ riêng trên các mục tiêu đã nghiệm thu.",
        note: "Không tính đồng bộ Git và việc chỉ kiểm thử. Duyệt kế hoạch ban đầu và nghiệm thu cuối là các bước dự kiến. Câu trả lời, duyệt trung gian, chạy lại hoặc tiếp tục thủ công được ghi riêng. Tự sửa và tự giao lại khi chưa nhận lệnh không phải can thiệp của bạn.",
      },
      {
        title: "So chi phí và phát hiện lặp",
        body: "Trong **Token burn**, chọn toàn kỳ và bỏ lọc theo Attempt. Mở **Token theo mục tiêu** để tìm phần việc dùng nhiều token. Xem cả số lượt Tester, tự sửa, cảnh báo lặp và phần đọc cache. Bấm tên để mở lại kế hoạch hoặc lần chạy gần nhất.",
        note: "Dự báo dùng trung vị số token của các mẫu cùng dự án đã đến bước duyệt, ưu tiên cùng model và quy trình. Từ 5 mẫu, P90 cho biết mức cao trong lịch sử. Dự báo nhiều bước nhân mức từng bước với số bước, kể cả bước tích hợp. Đây là tham khảo, không tự đặt trần.",
      },
      {
        title: "Tiếp tục kiểm tra từ checkpoint",
        body: "Nếu lượt viết mã bị ngắt khi đã có commit sạch, mở **Xem attempt → Checkpoint của worker**. Đối chiếu SHA và chọn **Xem diff đã lưu**. Khi đủ điều kiện, chọn **Chạy lại toàn bộ kiểm tra**. Factory tạo lượt mới trên commit đó, giữ nguyên số token cũ và không gọi lại agent viết mã.",
        note: "Với trạng thái unknown, đối soát tiến trình cũ trước. Mọi kiểm tra đều chạy lại. Tester độc lập vẫn phải chạy nếu quy trình yêu cầu và có thể dùng thêm token.",
      },
    ],
  },
  {
    id: "review",
    title: "Nghiệm thu và PR",
    intro:
      "Một agent báo xong chỉ là tín hiệu để bắt đầu review. Kết quả phải qua các kiểm tra và được duyệt đúng commit trước khi tính vào tiến độ.",
    terms:
      "review accept done approve reject Gitea GitHub Actions Docker CI pull request merge protected owner",
    tools: ["progress", "git"],
    next: "git",
    steps: [
      {
        title: "Xem bằng chứng",
        body: "Từ **Tiến độ** hoặc **Giao việc**, mở **Xem attempt**. Xem diff, commit gốc và commit đề xuất. Với lượt Tester, chủ dự án chọn **Mở báo cáo Tester** để đọc nhận xét và bằng chứng, **Lượt gốc** để xem thay đổi của Developer. Đối chiếu với từng log trong **Bằng chứng kiểm thử**, cả những phần ngoài phạm vi kể cả khi tất cả lệnh PASS.",
      },
      {
        title: "Tiếp tục khi Tester bị gián đoạn",
        body: "Từ dòng **Chờ Tester**, mở **Tiếp tục bước Tester** hoặc **Xem tình trạng Tester**. Kiểm tra model, quyền và run. Sau khi xử lý, xác nhận **Chạy Tester trên commit đã lưu** để giữ bản Developer đã làm. Khi có báo cáo, vào **Xem attempt** để **Chạy lại Tester** hoặc **Giao sửa theo Tester**. Mỗi lượt mới dùng token.",
        note: "Nếu yêu cầu hoặc nhánh đích đã đổi, chọn **Làm lại từ nhánh gốc**. Với task đơn có run cũ đã dừng hẳn, hãy chọn run mới có Tester bắt buộc. **Tiếp tục theo chỉ dẫn** đánh dấu lượt sửa bạn cho phép sau khi Factory đã dùng hết hai lượt tự sửa.",
      },
      {
        title: "Xem Logs của từng công việc",
        body: "Chủ dự án chọn **Logs** trên hàng công việc trong **Giao việc**, hoặc vào **Xem attempt → Logs → Xem nhật ký công việc**. Chọn lượt chạy theo mã, thời gian và tên Project Run. Xem lượt khác không đổi lượt đang duyệt.",
        note: "Khi lượt đang chạy, dùng **Tạm dừng theo dõi** để đọc hoặc **Làm mới** để cập nhật. Lọc theo nguồn, tải thêm sự kiện cũ và mở log kiểm thử hoặc báo cáo agent trước khi tìm. Chỉ tìm trong sự kiện đã tải và nội dung đang mở. Khi tệp log còn khớp với bằng chứng, owner có thể đọc **Nội dung mở rộng đã lọc** trong giới hạn 1 MiB. Nếu tệp đã dọn, giao diện chỉ còn trích đoạn cho đến khi trích đoạn hết hạn.",
      },
      {
        title: "Theo dõi Hoạt động của agent",
        body: "Chủ dự án mở **Giao việc → Logs → Hoạt động** hoặc **Xem attempt → Logs → Xem hoạt động**. Đổi **Lượt chạy** để xem lịch sử của cùng công việc. Khi lượt đang chạy, màn hình cập nhật khoảng 4 giây một lần. Dùng **Tạm dừng theo dõi** để đọc và **Làm mới** để lấy bản mới nhất.",
        note: "Bước **Đề xuất** chưa có tiến độ. Các trạng thái còn lại do công cụ lập kế hoạch ghi theo báo cáo của agent. Chỉ một số lệnh terminal có đầu ra đã lọc. Chuyển về **Nhật ký** để tra cứu sự kiện kỹ thuật cùng lượt, kể cả khi không còn bản ghi hoạt động.",
      },
      {
        title: "Đọc diff theo file",
        body: "Trong **Hoạt động**, chọn tên file ở **Thay đổi** để xem từng nhóm dòng. Dấu + màu xanh chỉ dòng thêm, dấu − màu đỏ chỉ dòng xóa. Bản xem trước trực tiếp có thể đổi. Một số file hoặc nội dung có thể bị ẩn, lọc hoặc rút gọn.",
        note: "Kế hoạch và kết quả terminal không thay thế bằng chứng nghiệm thu. Khi có bản bàn giao, đối chiếu SHA base và head từ mirror với **Thay đổi code** và mở log từng kiểm thử trước khi duyệt.",
      },
      {
        title: "Duyệt bản nội bộ",
        body: "Chủ dự án nhập **Lý do nghiệm thu** từ 5 ký tự và duyệt đúng SHA. Nếu cần thay đổi, ghi rõ tiêu chí còn thiếu rồi chọn **Yêu cầu sửa và giao lại**. Lượt mới dùng thêm token, giữ commit đã xem và chuyển nhận xét cho agent. Với Gitea, Factory đóng PR cũ trước khi giao sửa. Nếu chỉ từ chối, bạn có thể thử lại sau trên commit đó hoặc chọn bắt đầu lại khi nhánh gốc đã đổi.",
      },
      {
        title: "Mở PR GitHub trên máy worker tin cậy",
        body: "Quản trị viên bật **Cho phép mở PR trên GitHub.com** trong **Cấu hình** cho một clone local. Nhập owner/repo và remote. Đăng nhập gh trên worker, chuẩn bị Docker và image Python 3.13. Tạo run với **PR GitHub** rồi kiểm tra repo, tài khoản và nhánh đích.",
        note: "Worker có thể đẩy nhánh sau khi test đạt. Đồng bộ nguồn, thay đổi đường dẫn bảo vệ hoặc lịch sử nhiều commit cần duyệt trước khi đẩy. Xem từng commit, kể cả bản đã tự sửa. GitHub Actions có thể chạy ngay khi nhánh được tạo.",
      },
      {
        title: "Chọn check GitHub bắt buộc",
        body: "Để trống danh sách để chỉ yêu cầu test local trong Docker trên base và head. Nếu có job cần chờ, nhập chính xác mỗi tên một dòng. Check bắt buộc phải đạt trên đúng commit. Các check khác chỉ để tham khảo. Quy tắc bảo vệ nhánh của GitHub vẫn áp dụng.",
        note: "Một chủ dự án độc lập duyệt trong Factory. Trên GitHub, chuyển PR nháp sang Ready for review, lấy review đúng SHA và chọn **Create a merge commit**. Mở chi tiết lượt bàn giao ở **Tiến độ** để đồng bộ GitHub. Factory chỉ nghiệm thu khi đã xác minh merge và cập nhật mirror.",
      },
      {
        title: "Chuẩn bị chế độ PR Gitea",
        body: "Cần Docker đang chạy, Docker Compose v2, một chủ dự án thứ hai và các image sau trên daemon tương ứng. Với hai daemon, nạp Gitea trên daemon điều khiển và Python trên daemon CI. Các lệnh sau dành cho máy cá nhân dùng chung một daemon.",
        example: {
          label: "Nạp image cho PR local",
          code: "docker pull docker.gitea.com/gitea:1.22.6\ndocker pull python:3.13-slim-bookworm",
        },
        note: "CI chạy trên cả base và head trong container Python 3.13 không có mạng, không tải phụ thuộc hay khởi tạo submodule. Dùng lệnh hoạt động được trên cả hai revision.",
      },
      {
        title: "Giao việc cần PR",
        body: "Tạo run với **PR Gitea** và hồ sơ agent có quyền sửa. Chạy kiểm tra trước, Start, giao một task tạo thay đổi. Với PR, chế độ chỉ kiểm tra dùng cho đồng bộ nguồn qua Git tree. Một lượt chỉ đọc không tạo PR.",
      },
      {
        title: "Duyệt độc lập",
        body: "Chủ dự án khác người giao việc đăng nhập bằng tài khoản riêng. Kiểm tra base, head, CI và đường dẫn được bảo vệ. Xác nhận các tệp nhạy cảm nếu được yêu cầu, ghi lý do rồi bấm **Duyệt và xếp hàng**. Đợi worker xác minh lại, tích hợp và báo Đã nghiệm thu.",
        note: "Vai trò agent Reviewer không cấp quyền duyệt cho người dùng. Nếu SHA đã đổi, xem lại bản mới trước khi quyết định. Gitea của run là kho riêng, chưa phải repo nguồn.",
      },
      {
        title: "Nghiệm thu theo từng tiêu chí",
        body: "Trong **Cấu hình**, chủ dự án bật **Bắt buộc đối chiếu từng tiêu chí** và tạo run mới. Viết mỗi tiêu chí trên một dòng. Mở **Nghiệm thu sản phẩm**, ghi kết quả, bằng chứng và lệnh liên quan nếu có. Có thể lưu từng phần rồi quay lại.",
        note: "Người duyệt phải lưu bản đánh giá có đủ tiêu chí đạt trên đúng phiên bản. Với kế hoạch tích hợp, đánh giá các bước trên bản cuối. Sau đó vẫn cần duyệt bàn giao và tuân thủ chính sách PR.",
      },
      {
        title: "Xem và tải gói bàn giao",
        body: "Chủ dự án chọn **Thay đổi code → Xem gói bàn giao** khi đang chờ duyệt hoặc đã nghiệm thu. Đối chiếu cặp SHA. Chọn **Xem tệp** để đọc văn bản và diff. **Tải ZIP** cung cấp bản vá, manifest và mã kiểm tra. Trình duyệt cần HTTPS hoặc localhost để xác minh trước khi lưu.",
        note: "Gói thiếu tệp, tệp nhạy cảm hoặc không có thay đổi sẽ không có ZIP. Xem lại nội dung trước khi dùng hay chia sẻ. Tải gói không tự duyệt hoặc đưa mã lên máy chủ.",
      },
    ],
  },
  {
    id: "git",
    title: "Git và xung đột",
    intro:
      "Phân biệt repo nguồn, mirror của Factory và checkout của từng lượt. Việc nghiệm thu cập nhật mirror. Chỉ run GitHub được cấu hình riêng mới đẩy nhánh lên GitHub.com.",
    terms:
      "git tree export lấy code tải code checkout conflict đồng bộ branch merge sync xung đột sha pr upstream",
    tools: ["git", "conflicts"],
    next: "trouble",
    steps: [
      {
        title: "Xem thay đổi theo commit",
        body: "Trong **Git tree**, chọn nhánh và revision để xem lịch sử, cha của commit, diff và chênh lệch trước sau. Đối chiếu SHA với attempt đã duyệt. Một checkout có thay đổi chưa commit chưa phải kết quả đã tích hợp.",
      },
      {
        title: "Đồng bộ từ nguồn vào Factory",
        body: "Commit thay đổi ở nhánh nguồn trước. Mở **Git tree → Đồng bộ nguồn**, so sánh SHA nguồn và mirror rồi chọn **Đồng bộ và kiểm tra**. Chọn run PR phù hợp khi dự án yêu cầu PR. Mở **Xem lượt đồng bộ**, kiểm tra và nghiệm thu như một lần bàn giao mới.",
      },
      {
        title: "Phân loại xung đột",
        body: "Trong **Conflicts**, chọn Base và Head, bấm **Kiểm tra hai revision**. Chạm cùng tệp là cảnh báo. Kết quả thử merge theo hai SHA mới xác nhận xung đột Git. Tranh chấp giao việc là vấn đề quyền xử lý task, khác với lỗi merge.",
      },
      {
        title: "Xử lý và kiểm tra lại",
        body: "Xem tệp liên quan và người phụ trách. Sửa trên nhánh làm việc riêng, đưa commit mới vào quy trình review, chọn lại revision rồi kiểm tra lại. Nếu chưa có SHA mới, đánh dấu đã xem không thay đổi kết quả merge. Không reset hay clean checkout gốc để xử lý cảnh báo.",
      },
      {
        title: "Xuất mã đã nghiệm thu",
        body: "Chọn dự án để điền ID vào lệnh mẫu. Nếu còn thấy PROJECT_ID, hãy chọn đúng dự án trước khi sao chép. Trên máy local, từ gốc Agensh chạy lệnh export với **đường dẫn chưa tồn tại**. Lệnh xuất nhánh tích hợp của mirror vào một checkout mới. So sánh SHA vừa in với kết quả đã duyệt rồi dùng quy trình Git của nhóm để đưa về upstream.",
        example: {
          label: "Xuất nhánh tích hợp",
          code: cli + " export PROJECT_ID ../delivery-PROJECT_ID",
        },
        note: "Với Compose dùng factory/deploy/stack.sh admin export PROJECT_ID /archives/reviewed. Bản xuất không có remote. Export không thay thế sao lưu dữ liệu Factory.",
      },
      {
        title: "Phát hiện nhánh cũ hoặc phân kỳ",
        body: "Mở **Kiểm tra trước khi giao** để so mirror với nhánh nguồn đã đăng ký và bản ghi upstream có sẵn trên máy. Thời điểm cập nhật bản ghi có thể khác lần fetch gần nhất. Thao tác kiểm tra trước khi giao không liên hệ remote. Nếu cần, cập nhật bản ghi trong repo nguồn rồi làm mới trang.",
        note: "Nếu nguồn mới hơn, mở **Git tree**, kiểm tra diff và thực hiện đồng bộ qua nghiệm thu. Khi hai phía phân kỳ, đối chiếu commit riêng của từng nhánh và xử lý xung đột trước khi chạy tiếp. Khi mirror thay đổi sau lúc xem trước, làm mới để giao đúng commit.",
      },
    ],
  },
  {
    id: "admin",
    title: "Quyền và vận hành",
    intro:
      "Các lệnh local chạy từ gốc Agensh với cùng tài khoản hệ điều hành và cùng FACTORY_DATA như dịch vụ. Phân quyền riêng cho từng dự án.",
    terms:
      "owner operator viewer tài khoản mật khẩu quyền thành viên admin config backup restore migrate compose docker",
    next: "trouble",
    steps: [
      {
        title: "Thêm người dùng",
        body: "Quản trị viên tạo tài khoản, sau đó chủ dự án mở **Chi tiết dự án → Thành viên** để cấp quyền cho tên đó. Ví dụ dưới đây tạo tài khoản reviewer và hỏi mật khẩu trong terminal. Tên tài khoản không quyết định quyền.",
        example: {
          label: "Thêm tài khoản local",
          code: cli + " add-user reviewer",
        },
      },
      {
        title: "Cấp đúng quyền",
        body: "**Chỉ xem** đọc dữ liệu được phép. **Điều phối** có thể tạo task, chạy agent và tiêu ngân sách. **Chủ dự án** quản lý thành viên, lệnh kiểm tra, hồ sơ dự án và nghiệm thu. Chỉ cấp quyền chủ dự án cho người tin cậy. Tài khoản khởi tạo còn quản trị toàn Factory.",
      },
      {
        title: "Đặt lại mật khẩu",
        body: "Nếu quên mật khẩu, liên hệ quản trị viên host. Chủ hệ thống dùng factory reset-password USERNAME với đúng tên tài khoản. Lệnh thu hồi phiên cũ. Dừng cả API và worker trước khi đặt lại mật khẩu tài khoản khởi tạo, sau đó chạy lại dịch vụ. Không dùng init để đổi mật khẩu.",
      },
      {
        title: "Cấu hình trên host",
        body: "FACTORY_DATA mặc định là out/factory, chứa dữ liệu và log riêng. Mặc định dùng SQLite. FACTORY_DATABASE_URL chọn DB khác. FACTORY_MAX_WORKERS mặc định 2 slot. Đặt FACTORY_TASK_TIMEOUT để ấn định số giây mỗi tiến trình giao trực tiếp hoặc bỏ biến này cho Factory tự tính. FACTORY_CODEX_BINARY chọn CLI. Đặt FACTORY_AGENSH_ROOT tới gốc Agensh khi cài bằng wheel.",
        note: "Giữ bí mật ở máy chủ. Chỉ phục vụ giao diện cho nhóm tin cậy. Khi chạy qua HTTPS đặt FACTORY_SECURE_COOKIE=1. Xem factory/README.md để tra tất cả biến.",
      },
      {
        title: "Sao lưu trước khi nâng cấp",
        body: "Chờ xử lý xong các lượt và lệnh bàn giao, dừng cả API và worker. Dùng đúng phiên bản đang chạy để sao lưu vào một thư mục mới bên ngoài dữ liệu và Git. Kiểm tra bản sao trước khi đổi phiên bản và migrate.",
        example: {
          label: "Sao lưu local khi đã dừng",
          code:
            'archive="$HOME/factory-backup-$(date +%Y%m%d-%H%M%S)"\n' +
            cli +
            ' backup "$archive" &&\n  ' +
            cli +
            ' verify-backup "$archive"',
        },
        note: "Bảo vệ archive vì có lịch sử Git và dữ liệu dự án. Khôi phục trên thư mục mới với cùng schema. Sau restore, đối soát máy cũ và các lượt chưa xác nhận theo docs/factory-backup.md trước khi mở lại quyền ghi.",
      },
      {
        title: "Triển khai cho nhóm bằng Compose",
        body: "Dùng máy Linux riêng có Docker và Compose v2. Cấu hình thư mục mới ngoài Git, cổng và tài khoản vận hành theo docs/factory-operations.md. Hai daemon lồng nhau cần quyền đặc biệt. Chỉ chạy stack.sh init cho lần cài mới. Trên máy đã cài, dùng cùng cấu hình môi trường và kiểm tra dịch vụ như sau.",
        example: {
          label: "Kiểm tra Compose đã cài",
          code: "factory/deploy/stack.sh status\nfactory/deploy/stack.sh compose exec worker codex login status",
        },
      },
      {
        title: "Kiểm thử vận hành dài ngày",
        body: "Tại thư mục gốc repo Agensh đã cài môi trường Factory, chạy bài thử trên hai repo Git và DB SQLite tạm. Lệnh tạo API và worker riêng, kiểm tra hai slot, gửi lại cùng mã lệnh, khởi động lại dịch vụ và đối chiếu log cùng SHA. Không gọi model.",
        example: {
          label: "Chạy thử 48 giờ trên máy kiểm thử",
          code: "make -C factory endurance SOAK_SECONDS=172800 SOAK_INTERVAL=25",
        },
        note: "Giữ máy và terminal hoạt động. Xem kết quả cuối khi tiến trình thoát với mã 0. Bài này đo độ ổn định của điều phối và kiểm thử, không đo chất lượng trả lời của model.",
      },
    ],
  },
  {
    id: "trouble",
    title: "Xử lý sự cố",
    intro:
      "Bắt đầu từ đúng dự án, run và attempt. Đọc thông báo gần nhất trước khi gửi lại lệnh để tránh chạy trùng hoặc tiêu thêm token.",
    terms:
      "lỗi treo stuck failed preflight error pause queued worker offline không chạy mất kết nối 409 conflict timeout unknown retry",
    tools: ["sessions", "progress"],
    next: "start",
    steps: [
      {
        title: "Không thấy dự án hoặc nút bị khóa",
        body: "Kiểm tra tài khoản và dự án đang chọn. Nhờ chủ dự án kiểm tra quyền trong Chi tiết dự án. Nếu hệ thống vừa restore và ở chế độ chỉ đọc, cần đối soát trên host trước khi ghi. Nếu phiên hết hạn, đăng nhập lại rồi mở đúng dự án.",
      },
      {
        title: "Antigravity không thấy profile hoặc không chạy được",
        body: "Kiểm tra agy --version, mgy list và đăng nhập trên máy worker. Nếu worker dùng PATH khác terminal, đặt FACTORY_AGY_BINARY và FACTORY_MGY_BINARY là đường dẫn tuyệt đối. Kiểm tra MULTIGRAVITY_PROFILES_DIR nếu dùng thư mục riêng. Khởi động lại worker khi đổi biến môi trường và tải lại sau khi worker cập nhật.",
        note: "Nếu hết quota, kiểm tra mốc đặt lại trong **Agents & Models → Antigravity**. Chờ hạn mức mới hoặc chủ động tạo run khác sau khi kiểm tra task cũ. Nút Thử lại trong cùng run vẫn dùng profile của run đó.",
      },
      {
        title: "Worker ngoại tuyến hoặc chưa có model",
        body: "Kiểm tra dịch vụ worker và /readyz của API. Xác nhận worker và API dùng cùng phiên bản, DB, FACTORY_DATA và thư mục nguồn. Nếu worker chưa chạy riêng, khởi động đúng một tiến trình. Kiểm tra codex login status trên máy worker, đường dẫn CLI và sandbox. Đợi lần kiểm tra kế tiếp rồi mở lại Model Registry.",
      },
      {
        title: "Task nằm trong hàng đợi",
        body: "Trong **Sessions**, xem lý do chờ. Kiểm tra run đã Start chưa, Factory có tạm dừng không, worker còn slot không và phần token giữ chỗ. Với **Song song**, mỗi bước đợi các nhánh đầu vào qua Tester. Với duyệt cuối tuần tự, mỗi bước đợi bước trước ghép tạm. Khi duyệt từng việc, mọi phụ thuộc phải được nghiệm thu trước. Không bấm giao nhiều lần.",
      },
      {
        title: "Kiểm tra trước khi chạy bị lỗi",
        body: "Đọc chi tiết trong thanh Project Run. Kiểm tra nhánh có commit, repo còn truy cập được, có ít nhất một lệnh nghiệm thu và chương trình nằm trong PATH của worker. Với PR hãy kiểm tra Docker, Compose và image. Sửa môi trường rồi thử khởi động lại. Tạo run mới nếu phải đổi runtime hoặc lệnh.",
      },
      {
        title: "Linux từ chối mount cho sandbox Codex",
        body: "Với Compose, chạy lệnh dưới đây từ thư mục gốc Agensh trên máy đã đặt FACTORY_HOME. Lệnh kiểm tra quyền ghi bên trong và bên ngoài thư mục tạm của worker, không gọi model. Nếu bị chặn, nhờ quản trị viên kiểm tra AppArmor, seccomp và user namespaces. Giữ nguyên sandbox và dùng máy tương thích. Khi kiểm tra đạt, hãy thử khởi động lại run.",
        example: {
          label: "Kiểm tra sandbox Codex",
          code: "factory/deploy/stack.sh check-sandbox",
        },
      },
      {
        title: "Check thất bại hoặc quá thời gian",
        body: "Mở **Xem attempt** để đọc mã thoát, log và revision. So sánh môi trường clone mới với máy phát triển. Xem lại phụ thuộc, thư mục làm việc, quyền đọc ghi, timeout và thời hạn run. Sửa nguyên nhân rồi dùng **Thử lại trong lượt mới** nếu có. Với đồng bộ nguồn, tạo yêu cầu mới từ Git tree.",
      },
      {
        title: "Cấu hình cũ, lỗi 409 hoặc model không khả dụng",
        body: "Làm mới, đọc lại phiên bản và trạng thái hiện tại. Nếu thao tác trước đã thành công, không gửi lại. Đối chiếu model và reasoning ở task, run và hồ sơ. Khi quota cạn, kiểm tra lượt cũ rồi đổi cấu hình hoặc chờ hạn mức trước khi chủ động thử lại.",
      },
      {
        title: "Attempt ở trạng thái Chưa rõ",
        body: "Sau gián đoạn, Factory có thể giữ slot và chặn dự án để tránh chạy trùng. Không tự giao lại. Quản trị viên cần đối chiếu tiến trình, Git, CI và PR. Chỉ dùng lệnh recover sau khi xác nhận tiến trình cũ đã dừng. Xem docs/factory-recovery.md trên host, dùng stack.sh recover nếu chạy Compose.",
      },
      {
        title: "Đã nghiệm thu nhưng repo nguồn chưa đổi",
        body: "Kết quả ở mirror riêng. Xem SHA đã duyệt trong Git tree và dùng hướng dẫn xuất mã ở mục Git và xung đột. Đồng bộ nguồn là chiều từ nguồn vào Factory.",
      },
    ],
  },
];
