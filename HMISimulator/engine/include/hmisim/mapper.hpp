// Signal mapper backend: the commands behind the graphical mapper window (web/static/mapper.html).
// It loads a customer's vehicle database (JSON or DBC), suggests and checks connector rules
// against the fixed HMI database, previews a conversion, and writes the files a HIL run needs:
// connector profile, customer database, run scripts for Linux and Windows, and a README.
//
// Every file name the browser sends is kept inside the mapper folder (config/connectors).
#pragma once

#include <string>

#include "hmisim/json.hpp"
#include "hmisim/signal_db.hpp"

namespace hmisim {

class SignalMapper {
public:
    SignalMapper(const SignalDatabase& hmi, std::string dir);
    // cmd is one of mapper_info, mapper_list, mapper_open, mapper_load_db, mapper_auto, mapper_suggest,
    // mapper_check, mapper_preview, mapper_save. Fills reply fields into r; throws on errors.
    void handle(const std::string& cmd, const Json& req, Json& r) const;
    static bool is_mapper_command(const std::string& cmd) { return cmd.rfind("mapper_", 0) == 0; }
    const std::string& dir() const { return dir_; }

    // file generation, also used by tests: returns {name: content}
    static std::vector<std::pair<std::string, std::string>> make_files(const std::string& slug, const Json& profile,
                                                                       const Json& vehicle_raw, const Json& target);

private:
    std::string safe_path(const std::string& rel) const;   // throws when rel leaves the folder
    const SignalDatabase& hmi_;
    std::string dir_;
};

// "My Customer v2" -> "my_customer_v2"
std::string mapper_slug(const std::string& name);

}  // namespace hmisim
