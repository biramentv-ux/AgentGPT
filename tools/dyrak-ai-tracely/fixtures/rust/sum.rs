use std::io::{self, Read};

fn main() {
    let mut input = String::new();
    if io::stdin().read_to_string(&mut input).is_err() {
        std::process::exit(2);
    }
    let mut parts = input.split_whitespace();
    let (Some(a), Some(b)) = (parts.next(), parts.next()) else {
        std::process::exit(2);
    };
    if parts.next().is_some() {
        std::process::exit(2);
    }
    let first: i64 = a.parse().unwrap_or_else(|_| std::process::exit(2));
    let second: i64 = b.parse().unwrap_or_else(|_| std::process::exit(2));
    let sum = first.checked_add(second).unwrap_or_else(|| std::process::exit(3));
    println!("{sum}");
}
